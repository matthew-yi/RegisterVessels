# Register Vessels

Register two single-channel, two-photon TIFF z-stacks and compare the
same imaging window across sessions. The desktop app aligns the
comparison stack to the baseline grid and shows magenta/green previews
throughout the registered stack.

## Setup

Install Python 3.11 or newer with Tkinter. Keep the setup and launch
files alongside the Python scripts and `requirements.txt`.

| Platform | Run once after copying the project | Open the app |
| --- | --- | --- |
| macOS | Double-click **First Time Setup.command** | Double-click **Launch Register Vessels.command** |
| Windows | Double-click **First Time Setup.bat** | Double-click **Launch Register Vessels.bat** |

Setup uses the internet to create the project’s `.venv`, install dependencies,
and check imports. If setup fails, it restores any previous environment.
Fiji is optional and can be used to view the exported composite.

From a macOS or Linux terminal, run `python3 install_register_vessels.py`
for setup and `./.venv/bin/python register_vessels_app.py` to open the app.
On Windows, the equivalent commands are `py -3 install_register_vessels.py`
and `.venv\Scripts\python.exe register_vessels_app.py`.

## Run a registration

1. Select the baseline TIFF, comparison TIFF, and output folder.
2. Check the XY pixel size and Z step in microns. The defaults are
   1.15201263662841 µm/pixel for the rig's 20×/zoom-1 setting and
   1.0 µm/step in Z.
3. Set **Slices per average** to the number of adjacent Z-slices to combine.
   The default of 1 keeps every slice. For example, 3 averages slices 1–3,
   then 4–6, and so on. The last group uses any remaining slices.
   Set the PNG preview count (0 to export only the TIFF) and click
   **Register stacks**.
4. The **Registered Stack** viewer opens in a separate window. Drag the slice
   slider to browse the registered stack. Use **Baseline color**
   and **Comparison color** to change the overlay. The default colors are
   magenta and green.
5. Use **Open registered TIFF** to browse an existing composite without
   running registration again. Display colors apply to the in-app overlay.

### Inspect signal differences

Select **Difference** in the Registered Stack viewer. Orange shows stronger
comparison signal and blue shows weaker comparison signal. The threshold
(default 10%) hides small signed differences. Each channel uses a fixed
brightness scale estimated from the full stack, so the threshold stays
comparable as you scroll. Switch back to **Overlay** to inspect a candidate.

For slice-level inspection, register with **Slices per average** set to 1.
The viewer uses the slices stored in the TIFF you open. Pay particular
attention to stack edges, where resampling can pad the comparison with zeros,
and to paired orange and blue rims, which can indicate residual misalignment.

To try the supplied stacks, select `ZSeries-02132026-0949-007.tif` as
baseline and `ZSeries-03312026-1130-030.tif` as comparison. The app
suggests a separate `registration_output` folder alongside the baseline.

## Outputs

- `registered_composite.tif` is a two-channel Fiji hyperstack in Composite
  mode. Channel 1 is the baseline, and channel 2 is the comparison
  resampled onto the baseline grid. Averaging runs separately on both
  channels after registration. The TIFF records the nominal Z step between
  full groups, which is the input Z step multiplied by the group size.
  In Fiji, use **Image > Color > Channels Tool** to set channel 1 to a
  magenta LUT and channel 2 to green.
- `preview_zN.png` is an overlay at zero-based output slice N.
  Magenta shows baseline signal, green shows comparison signal, and
  bright overlap appears white.

Both inputs should have the same voxel spacing and a roughly overlapping
field of view and orientation. Rigid registration corrects whole-volume
translation and rotation. Local tissue distortion requires a separate
non-rigid registration workflow.

## Command line

The original command-line entry point also works.

```sh
python register_vessels.py \
  --baseline /path/to/baseline.tif \
  --comparison /path/to/comparison.tif \
  --out-dir /path/to/output_folder
```

Optional flags are `--pixel-size-xy`, `--pixel-size-z`, `--n-previews`,
and `--slices-per-average`. Use `--help` for details.
