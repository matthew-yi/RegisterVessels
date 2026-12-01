#!/usr/bin/env python3
"""
register_vessels.py

Aligns two two-photon ZSeries TIFF stacks (e.g. a baseline and a
follow-up imaging session of the same chronic window) so they share
the same x/y/z grid, then writes:

  1. A 2-channel Fiji-ready composite TIFF (baseline = ch1, aligned
     comparison = ch2) that you can scroll through in ImageJ/Fiji
     with both sessions moving through depth together.
  2. A few preview PNGs at different depths showing the overlay
     (baseline = magenta, comparison = green, white = unchanged),
     so you can sanity-check the alignment without opening Fiji.

USAGE
    python3 register_vessels.py --baseline path/to/baseline.tif \
                                 --comparison path/to/comparison.tif \
                                 --out-dir path/to/output_folder

Both inputs should be single-channel ImageJ-format z-stacks (the
kind PrairieView/ScanImage export), same X/Y pixel size, roughly
overlapping z-range and field of view. If your microscope's pixel
size differs from the default below, pass --pixel-size-xy.

REQUIREMENTS
    pip install tifffile numpy SimpleITK Pillow --break-system-packages

WHAT IT DOES, BRIEFLY
    1. Downsamples both volumes 4x in x/y for a fast initial search.
    2. Finds the best rigid-body transform (translate + rotate, no
       stretching) that lines up the comparison volume onto the
       baseline volume, using SimpleITK's registration framework.
    3. Applies that transform to the FULL-resolution comparison
       volume, resampling it onto the baseline's exact grid.
    4. Saves everything as a composite stack and preview images.

This performs RIGID registration only (whole-volume shift + rotation,
no local warping). It corrects for repositioning between imaging
sessions (window angle, stage offset). It will NOT correct for local
tissue distortion or genuinely different curvature of individual
vessels between sessions -- for that you'd want a follow-up non-rigid
(elastic/B-spline) registration step.
"""

import argparse
from pathlib import Path
import os
import math
import time

import numpy as np
import tifffile as tf
import SimpleITK as sitk
from PIL import Image


def load_stack(path):
    with tf.TiffFile(path) as tif:
        series = tif.series[0]
        if series.axes not in {"ZYX", "QYX", "IYX"}:
            raise ValueError(
                f"{path}: expected a single-channel z-stack, "
                f"got axes {series.axes} and shape {series.shape}"
            )
        return series.asarray().astype(np.float32)


def register(base_vol, comp_vol, spacing_xy, spacing_z, xy_downsample=4, verbose=True, log=print):
    """Find the rigid transform that maps comp_vol onto base_vol's frame.
    Returns a sitk transform (in physical/micron space, so it can be
    applied directly to full-resolution volumes)."""
    spacing_full = (spacing_xy, spacing_xy, spacing_z)

    base_ds = base_vol[:, ::xy_downsample, ::xy_downsample]
    comp_ds = comp_vol[:, ::xy_downsample, ::xy_downsample]
    spacing_ds = (spacing_xy * xy_downsample, spacing_xy * xy_downsample, spacing_z)

    fixed = sitk.GetImageFromArray(base_ds)
    fixed.SetSpacing(spacing_ds)
    moving = sitk.GetImageFromArray(comp_ds)
    moving.SetSpacing(spacing_ds)

    initial_transform = sitk.CenteredTransformInitializer(
        fixed, moving, sitk.Euler3DTransform(),
        sitk.CenteredTransformInitializerFilter.GEOMETRY
    )

    reg = sitk.ImageRegistrationMethod()
    reg.SetMetricAsMattesMutualInformation(numberOfHistogramBins=32)
    reg.SetMetricSamplingStrategy(reg.RANDOM)
    reg.SetMetricSamplingPercentage(0.3)
    reg.SetInterpolator(sitk.sitkLinear)
    reg.SetOptimizerAsRegularStepGradientDescent(
        learningRate=2.0, minStep=1e-3, numberOfIterations=80,
        gradientMagnitudeTolerance=1e-6
    )
    reg.SetOptimizerScalesFromPhysicalShift()
    reg.SetShrinkFactorsPerLevel(shrinkFactors=[2, 1])
    reg.SetSmoothingSigmasPerLevel(smoothingSigmas=[1, 0])
    reg.SmoothingSigmasAreSpecifiedInPhysicalUnitsOn()
    reg.SetInitialTransform(initial_transform, inPlace=False)

    if verbose:
        def cb():
            log(f"  iter {reg.GetOptimizerIteration():3d}  metric={reg.GetMetricValue():.4f}")
        reg.AddCommand(sitk.sitkIterationEvent, cb)

    t0 = time.time()
    final_transform = reg.Execute(fixed, moving)
    if verbose:
        log(f"Registration done in {time.time()-t0:.1f}s  "
            f"stop reason: {reg.GetOptimizerStopConditionDescription()}")

    return final_transform, spacing_full


def apply_transform_full_res(base_vol, comp_vol, transform, spacing_full):
    fixed = sitk.GetImageFromArray(base_vol)
    fixed.SetSpacing(spacing_full)
    moving = sitk.GetImageFromArray(comp_vol)
    moving.SetSpacing(spacing_full)

    resampler = sitk.ResampleImageFilter()
    resampler.SetReferenceImage(fixed)
    resampler.SetInterpolator(sitk.sitkLinear)
    resampler.SetDefaultPixelValue(0)
    resampler.SetTransform(transform)
    comp_registered = resampler.Execute(moving)
    return sitk.GetArrayFromImage(comp_registered)


def save_composite_tiff(base_vol, comp_reg_vol, out_path, spacing_xy, spacing_z=1.0):
    base_u16 = np.clip(base_vol, 0, 65535).astype(np.uint16)
    comp_u16 = np.clip(comp_reg_vol, 0, 65535).astype(np.uint16)
    z, y, x = base_u16.shape
    composite = np.zeros((z, 2, y, x), dtype=np.uint16)
    composite[:, 0] = base_u16
    composite[:, 1] = comp_u16
    tf.imwrite(
        out_path, composite, imagej=True,
        metadata={'axes': 'ZCYX', 'mode': 'composite', 'unit': 'um', 'spacing': spacing_z},
        resolution=(1 / spacing_xy, 1 / spacing_xy),
    )


def average_z_slices(volume, group_size):
    """Average consecutive, non-overlapping groups along Z."""
    if group_size == 1:
        return volume

    depth, height, width = volume.shape
    full_groups, remainder = divmod(depth, group_size)
    averaged = np.empty((full_groups + bool(remainder), height, width), dtype=np.float32)
    if full_groups:
        full = volume[:full_groups * group_size].reshape(
            full_groups, group_size, height, width
        )
        full.mean(axis=1, out=averaged[:full_groups])
    if remainder:
        volume[-remainder:].mean(axis=0, out=averaged[-1])
    return averaged


def preview_indices(depth, count):
    return np.linspace(0, depth - 1, min(count, depth), dtype=int)


def save_preview_frames(base_vol, comp_reg_vol, out_dir, n_previews=4):
    hi_b = np.percentile(base_vol, 99.7)
    hi_c = np.percentile(comp_reg_vol, 99.7)
    if hi_b <= 0:
        hi_b = max(1, base_vol.max())
    if hi_c <= 0:
        hi_c = max(1, comp_reg_vol.max())
    paths = []
    for zi in preview_indices(base_vol.shape[0], n_previews):
        b = np.clip(base_vol[zi] / hi_b, 0, 1)
        c = np.clip(comp_reg_vol[zi] / hi_c, 0, 1)
        b8 = (b * 255).astype(np.uint8)
        c8 = (c * 255).astype(np.uint8)
        rgb = np.zeros((*b8.shape, 3), dtype=np.uint8)
        rgb[..., 0] = b8   # baseline -> red channel (magenta w/ blue below)
        rgb[..., 1] = c8   # comparison -> green channel
        rgb[..., 2] = b8   # baseline -> blue channel
        path = os.path.join(out_dir, f"preview_z{zi}.png")
        Image.fromarray(rgb).save(path)
        paths.append(path)
    return paths


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--baseline", required=True, help="Path to baseline z-stack TIFF")
    p.add_argument("--comparison", required=True, help="Path to comparison z-stack TIFF")
    p.add_argument("--out-dir", required=True, help="Folder to write outputs into")
    p.add_argument("--pixel-size-xy", type=float, default=1.15201263662841,
                    help="Microns per pixel in x/y (default: matches this rig's 20x/zoom1 setting)")
    p.add_argument("--pixel-size-z", type=float, default=1.0,
                    help="Microns per z-step (default: 1.0)")
    p.add_argument("--n-previews", type=int, default=4, help="Number of preview PNGs to save")
    p.add_argument("--slices-per-average", type=int, default=1,
                   help="Adjacent Z-slices to average after registration (default: 1)")
    args = p.parse_args()

    try:
        run_registration(args.baseline, args.comparison, args.out_dir,
                         args.pixel_size_xy, args.pixel_size_z, args.n_previews,
                         log=lambda message: print(message, flush=True),
                         slices_per_average=args.slices_per_average)
    except (OSError, ValueError, RuntimeError) as error:
        p.exit(1, f"Registration failed: {error}\n")


def run_registration(baseline, comparison, out_dir, spacing_xy, spacing_z,
                     n_previews, log=print, confirm_outputs=None, *, slices_per_average=1):
    for label, spacing in (("XY pixel size", spacing_xy), ("Z step", spacing_z)):
        if not math.isfinite(spacing) or spacing <= 0:
            raise ValueError(f"{label} must be a finite positive number.")
    if n_previews < 0:
        raise ValueError("Preview count must be zero or greater.")

    if slices_per_average < 1:
        raise ValueError("Slices per average must be at least 1.")

    log("Loading stacks...")
    base_vol = load_stack(baseline)
    comp_vol = load_stack(comparison)
    log(f"Baseline: {base_vol.shape} (z, y, x)")
    log(f"Comparison: {comp_vol.shape} (z, y, x)")

    depth = base_vol.shape[0]
    group_size = min(slices_per_average, depth)
    output_depth = (depth + group_size - 1) // group_size

    output = Path(out_dir)
    composite = output / "registered_composite.tif"
    targets = [composite, *(output / f"preview_z{z}.png"
                            for z in preview_indices(output_depth, n_previews))]
    inputs = [Path(path).resolve() for path in (baseline, comparison)]
    for target in targets:
        if target.resolve() in inputs or (target.exists() and
                any(target.samefile(path) for path in inputs)):
            raise ValueError(f"Output would overwrite an input stack: {target}")
    existing = [target for target in targets if target.exists()]
    if confirm_outputs and existing and not confirm_outputs(existing):
        return None

    log("Registering stacks...")
    transform, spacing = register(base_vol, comp_vol, spacing_xy, spacing_z, log=log)
    log("Resampling comparison onto the baseline grid...")
    comp_registered = apply_transform_full_res(base_vol, comp_vol, transform, spacing)

    if group_size > 1:
        log(f"Averaging groups of up to {group_size} Z-slices per channel "
            f"({depth} slices → {output_depth}).")
        base_vol = average_z_slices(base_vol, group_size)
        comp_registered = average_z_slices(comp_registered, group_size)

    output.mkdir(parents=True, exist_ok=True)
    log(f"Writing {composite}")
    save_composite_tiff(base_vol, comp_registered, composite, spacing_xy, spacing_z * group_size)
    previews = []
    if n_previews:
        log(f"Writing {len(targets) - 1} preview frames...")
        previews = save_preview_frames(base_vol, comp_registered, output, n_previews)
    log("Done. Open the composite TIFF in Fiji to scroll through the registered stack.")
    return composite, previews


if __name__ == "__main__":
    main()
