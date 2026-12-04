#!/usr/bin/env python3
"""Desktop interface for the vessel registration workflow."""

import argparse
from pathlib import Path
from queue import Empty, Queue
from threading import Thread
import tkinter as tk
from tkinter import colorchooser, filedialog, messagebox, ttk


def difference_overlay(signals, threshold):
    """Render normalized comparison minus baseline as an RGB heatmap."""
    import numpy as np

    delta = signals[1] - signals[0]
    strength = np.clip((np.abs(delta) - threshold) / (1 - threshold), 0, 1)
    rgb = np.zeros((*delta.shape, 3), dtype=np.float32)
    stronger = delta > 0
    rgb[..., 0] = np.where(stronger, 255, 0) * strength
    rgb[..., 1] = np.where(stronger, 155, 180) * strength
    rgb[..., 2] = np.where(stronger, 0, 255) * strength
    return rgb


class RegistrationApp:
    def __init__(self, root):
        self.root = root
        self.events = Queue()
        self.running = False
        self.stack = None
        self.signal_levels = None
        self.colors = ["#ff00ff", "#00ff00"]
        self.image = None
        self.render_job = None

        root.title("Register Vessels")
        root.minsize(660, 360)
        root.geometry("720x395+30+60")
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.columnconfigure(0, weight=1)
        root.rowconfigure(0, weight=1)

        panel = ttk.Frame(root, padding=18)
        panel.grid(sticky="nsew")
        panel.columnconfigure(1, weight=1)
        panel.rowconfigure(6, weight=1)

        self.baseline = tk.StringVar()
        self.comparison = tk.StringVar()
        self.output = tk.StringVar()
        for row, (label, value, directory) in enumerate((
            ("Baseline TIFF", self.baseline, False),
            ("Comparison TIFF", self.comparison, False),
            ("Output folder", self.output, True),
        )):
            ttk.Label(panel, text=label).grid(row=row, column=0, sticky="w", pady=4)
            ttk.Entry(panel, textvariable=value).grid(
                row=row, column=1, sticky="ew", padx=10)
            ttk.Button(panel, text="Browse…", command=lambda v=value, d=directory:
                       self.browse(v, d)).grid(row=row, column=2)

        settings = ttk.Frame(panel)
        settings.grid(row=3, columnspan=3, sticky="w", pady=(10, 8))
        self.xy = tk.StringVar(value="1.15201263662841")
        self.z = tk.StringVar(value="1.0")
        self.count = tk.StringVar(value="4")
        self.slices_per_average = tk.StringVar(value="1")
        for i, (label, value) in enumerate((
            ("XY (µm/pixel)", self.xy), ("Z (µm/step)", self.z),
            ("Preview count", self.count), ("Slices per average", self.slices_per_average),
        )):
            row, pair = divmod(i, 2)
            ttk.Label(settings, text=label).grid(row=row, column=pair * 2,
                                                 sticky="w", padx=(0, 5), pady=2)
            ttk.Entry(settings, textvariable=value, width=12).grid(
                row=row, column=pair * 2 + 1, padx=(0, 12), pady=2)

        actions = ttk.Frame(panel)
        actions.grid(row=4, columnspan=3, sticky="ew")
        actions.columnconfigure(1, weight=1)
        self.run_button = ttk.Button(actions, text="Register stacks", command=self.start)
        self.run_button.grid(row=0, column=0, padx=(0, 10))
        self.open_button = ttk.Button(actions, text="Open registered TIFF…",
                                      command=self.browse_composite)
        self.open_button.grid(row=0, column=2, padx=(10, 0))
        self.progress = ttk.Progressbar(actions, mode="indeterminate")
        self.progress.grid(row=0, column=1, sticky="ew")

        self.status = tk.StringVar(value="Select two TIFF stacks and an output folder.")
        ttk.Label(panel, textvariable=self.status, wraplength=600).grid(
            row=5, columnspan=3, sticky="w", pady=6)
        self.log = tk.Text(panel, height=5, wrap="word", state="disabled")
        self.log.grid(row=6, columnspan=3, sticky="nsew")
        self.create_viewer()
        root.after(100, self.poll)

    def create_viewer(self):
        self.viewer = tk.Toplevel(self.root)
        self.viewer.withdraw()
        self.viewer.title("Registered Stack")
        self.viewer.minsize(360, 360)
        screen_width = self.viewer.winfo_screenwidth()
        screen_height = self.viewer.winfo_screenheight()
        height = min(705, max(360, screen_height - 120))
        x = max(30, screen_width - 690)
        self.viewer.geometry(f"660x{height}+{x}+60")
        self.viewer.protocol("WM_DELETE_WINDOW", self.viewer.withdraw)
        self.viewer.columnconfigure(0, weight=1)
        self.viewer.rowconfigure(0, weight=1)

        panel = ttk.Frame(self.viewer, padding=12)
        panel.grid(sticky="nsew")
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(0, weight=1)

        self.preview = tk.Canvas(panel, background="black", highlightthickness=0,
                                 width=1, height=1)
        self.preview.grid(row=0, sticky="nsew", pady=(0, 8))
        self.preview_item = self.preview.create_image(0, 0)
        self.preview.bind("<Configure>", self.schedule_render)

        controls = ttk.Frame(panel)
        controls.grid(row=1, sticky="ew")
        controls.columnconfigure(0, weight=1)
        self.slice_index = tk.IntVar(value=0)
        self.slider = tk.Scale(controls, from_=0, to=0, orient="horizontal",
                               variable=self.slice_index, showvalue=False,
                               state="disabled")
        self.slice_index.trace_add("write", self.schedule_render)
        self.slider.grid(row=0, column=0, sticky="ew")
        self.caption = ttk.Label(controls, text="Slice —", width=16, anchor="center")
        self.caption.grid(row=0, column=1)

        view_controls = ttk.Frame(panel)
        view_controls.grid(row=2, sticky="ew", pady=(6, 0))
        self.view_mode = tk.StringVar(value="Overlay")
        for mode in ("Overlay", "Difference"):
            ttk.Radiobutton(view_controls, text=mode, value=mode, variable=self.view_mode,
                            command=self.change_view).pack(side="left", padx=(0, 8))

        self.difference_controls = ttk.Frame(panel)
        self.difference_controls.columnconfigure(1, weight=1)
        ttk.Label(self.difference_controls, text="Difference threshold (%)").grid(
            row=0, column=0, padx=(0, 8))
        self.threshold = tk.IntVar(value=10)
        ttk.Scale(self.difference_controls, from_=0, to=95, variable=self.threshold,
                  orient="horizontal").grid(row=0, column=1, sticky="ew")
        self.threshold_label = ttk.Label(self.difference_controls, text="10%", width=5)
        self.threshold_label.grid(row=0, column=2, padx=(8, 0))
        self.threshold.trace_add("write", self.change_threshold)
        ttk.Label(self.difference_controls,
                  text="Orange: stronger comparison   •   Blue: weaker comparison").grid(
                      row=1, column=0, columnspan=3, pady=(4, 0))

        self.color_controls = ttk.Frame(panel)
        self.color_controls.grid(row=3, sticky="ew", pady=(8, 0))
        self.color_controls.columnconfigure(0, weight=1)
        colors = ttk.Frame(self.color_controls)
        colors.grid(row=0, column=0)
        self.swatches = []
        for channel, name in enumerate(("Baseline", "Comparison")):
            ttk.Button(colors, text=f"{name} color…",
                       command=lambda i=channel: self.choose_color(i)).pack(side="left")
            swatch = tk.Canvas(colors, width=16, height=16, highlightthickness=1,
                               background=self.colors[channel])
            swatch.pack(side="left", padx=(4, 12))
            self.swatches.append(swatch)

        levels = ttk.Frame(self.color_controls)
        levels.grid(row=1, column=0, sticky="ew", pady=(4, 0))
        levels.columnconfigure(1, weight=1)
        levels.columnconfigure(3, weight=1)
        ttk.Label(levels, text="Brightness").grid(row=0, column=1, columnspan=2)
        ttk.Label(levels, text="Contrast").grid(row=0, column=3, columnspan=2)
        self.brightness = []
        self.contrast = []
        for row, name in enumerate(("Baseline", "Comparison", "Both"), start=1):
            ttk.Label(levels, text=name).grid(row=row, column=0, sticky="w", padx=(0, 8))
            for column, variables, default, minimum, maximum, fmt in (
                (1, self.brightness, 0, -100, 100, "{:+.0f}%"),
                (3, self.contrast, 100, 25, 300, "{:.0f}%"),
            ):
                value = tk.DoubleVar(value=default)
                variables.append(value)
                ttk.Scale(levels, from_=minimum, to=maximum, variable=value).grid(
                    row=row, column=column, sticky="ew")
                label = ttk.Label(levels, text=fmt.format(default), width=6, anchor="e")
                label.grid(row=row, column=column + 1, padx=(0, 6))
                value.trace_add("write", lambda *_args, v=value, out=label, f=fmt:
                                self.display_level_changed(v, out, f))
        ttk.Button(levels, text="Reset brightness and contrast",
                   command=self.reset_display_levels).grid(row=4, columnspan=5, pady=(4, 0))

    def display_level_changed(self, value, label, fmt):
        label.configure(text=fmt.format(value.get()))
        self.schedule_render()

    def reset_display_levels(self):
        for brightness, contrast in zip(self.brightness, self.contrast):
            brightness.set(0)
            contrast.set(100)

    def browse(self, value, directory):
        if directory:
            selected = filedialog.askdirectory(parent=self.root, mustexist=False)
        else:
            selected = filedialog.askopenfilename(
                parent=self.root, filetypes=[("TIFF stacks", ("*.tif", "*.tiff")),
                                             ("All files", "*")])
        if selected:
            value.set(selected)
            if value is self.baseline and not self.output.get():
                self.output.set(str(Path(selected).parent / "registration_output"))

    def start(self):
        try:
            paths = [field.get().strip() for field in
                     (self.baseline, self.comparison, self.output)]
            if not all(paths):
                raise ValueError("Select both input stacks and an output folder.")
            if not all(Path(path).expanduser().is_file() for path in paths[:2]):
                raise ValueError("Both input paths must point to TIFF files.")
            settings = float(self.xy.get()), float(self.z.get()), int(self.count.get())
            try:
                slices_per_average = int(self.slices_per_average.get())
            except ValueError:
                raise ValueError("Slices per average must be a positive whole number.") from None
            if slices_per_average < 1:
                raise ValueError("Slices per average must be a positive whole number.")
        except ValueError as error:
            messagebox.showerror("Check registration settings", str(error), parent=self.root)
            return

        self.running = True
        self.run_button.state(["disabled"])
        self.open_button.state(["disabled"])
        self.progress.start()
        self.status.set("Starting registration…")
        self.log.configure(state="normal")
        self.log.delete("1.0", "end")
        self.log.configure(state="disabled")
        self.stack = None
        self.viewer.withdraw()
        self.slider.configure(state="disabled")
        self.render_slice()
        Thread(target=self.run, args=([Path(path).expanduser() for path in paths],
                                      settings, slices_per_average)).start()

    def run(self, paths, settings, slices_per_average):
        def confirm_outputs(existing):
            reply = Queue()
            self.events.put(("confirm", (existing, reply)))
            return reply.get()

        try:
            from register_vessels import run_registration

            result = run_registration(*paths, *settings,
                                      log=lambda line: self.events.put(("log", line)),
                                      confirm_outputs=confirm_outputs,
                                      slices_per_average=slices_per_average)
        except ModuleNotFoundError as error:
            self.events.put(("error", f"{error}. Install the packages in requirements.txt."))
        except Exception as error:
            self.events.put(("error", str(error)))
        else:
            self.events.put(("done", result))

    def poll(self):
        try:
            while True:
                kind, payload = self.events.get_nowait()
                if kind == "log":
                    self.log.configure(state="normal")
                    self.log.insert("end", payload + "\n")
                    self.log.see("end")
                    self.log.configure(state="disabled")
                    if not payload.startswith("  iter"):
                        self.status.set(payload)
                elif kind == "confirm":
                    existing, reply = payload
                    names = "\n".join(path.name for path in existing[:8])
                    if len(existing) > 8:
                        names += f"\n…and {len(existing) - 8} more"
                    reply.put(messagebox.askyesno(
                        "Replace existing outputs?",
                        f"Replace these files in {existing[0].parent}?\n\n{names}",
                        parent=self.root))
                else:
                    self.running = False
                    self.run_button.state(["!disabled"])
                    self.open_button.state(["!disabled"])
                    self.progress.stop()
                    if kind == "error":
                        self.status.set("Registration failed.")
                        messagebox.showerror("Registration failed", payload, parent=self.root)
                    elif payload is None:
                        self.status.set("Registration cancelled.")
                    else:
                        composite, _ = payload
                        if self.open_composite(composite):
                            self.status.set(f"Saved {composite}")
        except Empty:
            pass
        self.root.after(100, self.poll)

    def browse_composite(self):
        selected = filedialog.askopenfilename(
            parent=self.root, title="Open registered composite TIFF",
            filetypes=[("TIFF stacks", ("*.tif", "*.tiff")), ("All files", "*")])
        if selected:
            self.open_composite(selected)

    def open_composite(self, path):
        try:
            import numpy as np
            import tifffile

            with tifffile.TiffFile(path) as tif:
                series = tif.series[0]
                if series.axes not in {"ZCYX", "CYX"} or series.shape[-3] != 2:
                    raise ValueError("Choose a two-channel registered composite TIFF.")
            stack = tifffile.memmap(path, series=0, mode="r")
            if stack.ndim == 3:
                stack = stack[np.newaxis]

            # Keep brightness fixed while scrolling, using samples across the volume.
            depth_step = max(1, stack.shape[0] // 32)
            sample = stack[::depth_step, :, ::4, ::4]
            levels = []
            for channel in range(2):
                high = np.percentile(sample[:, channel], 99.7)
                if high <= 0:
                    high = stack[:, channel].max()
                levels.append(max(1, high))
        except (OSError, ValueError, IndexError, ImportError) as error:
            self.status.set(f"Could not display {path}")
            messagebox.showerror("Could not open registered TIFF", str(error), parent=self.root)
            return False

        self.stack = stack
        self.signal_levels = levels
        self.slider.configure(to=stack.shape[0] - 1, state="normal")
        self.slice_index.set(0)
        self.status.set(f"Viewing {path}")
        self.viewer.title(f"Registered Stack — {Path(path).name}")
        self.viewer.deiconify()
        self.viewer.lift()
        self.schedule_render()
        return True

    def change_view(self):
        if self.view_mode.get() == "Difference":
            self.color_controls.grid_remove()
            self.difference_controls.grid(row=3, sticky="ew", pady=(8, 0))
        else:
            self.difference_controls.grid_remove()
            self.color_controls.grid()
        self.schedule_render()

    def change_threshold(self, *_args):
        self.threshold_label.configure(text=f"{self.threshold.get()}%")
        self.schedule_render()

    def choose_color(self, channel):
        name = ("Baseline", "Comparison")[channel]
        _, color = colorchooser.askcolor(color=self.colors[channel],
                                         title=f"{name} signal color", parent=self.viewer)
        if color:
            self.colors[channel] = color
            self.swatches[channel].configure(background=color)
            self.schedule_render()

    def schedule_render(self, *_args):
        if self.render_job is None:
            self.render_job = self.root.after_idle(self.render_slice)

    def render_slice(self):
        if self.render_job is not None:
            self.root.after_cancel(self.render_job)
            self.render_job = None
        if self.stack is None:
            self.preview.itemconfigure(self.preview_item, image="")
            self.image = None
            self.caption.configure(text="Slice —")
            return

        import numpy as np
        from PIL import Image, ImageTk

        index = self.slice_index.get()
        width, height = self.preview.winfo_width(), self.preview.winfo_height()
        signals = self.stack[index].astype(np.float32)
        signals /= np.asarray(self.signal_levels, dtype=np.float32)[:, None, None]
        if self.view_mode.get() == "Difference":
            rgb = difference_overlay(signals, self.threshold.get() / 100)
        else:
            both_brightness = self.brightness[2].get() / 100
            both_contrast = self.contrast[2].get() / 100
            for channel, signal in enumerate(signals):
                brightness = self.brightness[channel].get() / 100 + both_brightness
                contrast = self.contrast[channel].get() / 100 * both_contrast
                # Apply both controls around midgray before clipping the display.
                signal *= contrast
                signal += 0.5 * (1 - contrast) + brightness
            np.clip(signals, 0, 1, out=signals)
            rgb = np.zeros((*signals.shape[1:], 3), dtype=np.float32)
            for signal, color in zip(signals, self.colors):
                tint = np.asarray(self.root.winfo_rgb(color), dtype=np.float32) / 257
                rgb += signal[..., None] * tint
        overlay = Image.fromarray(np.clip(rgb, 0, 255).astype(np.uint8))
        overlay.thumbnail((width, height), Image.Resampling.BILINEAR)
        self.image = ImageTk.PhotoImage(overlay, master=self.root)
        self.preview.coords(self.preview_item, width // 2, height // 2)
        self.preview.itemconfigure(self.preview_item, image=self.image)
        self.caption.configure(text=f"Slice {index + 1} / {self.stack.shape[0]}")

    def close(self):
        if self.running:
            messagebox.showinfo("Registration in progress",
                                "Wait for registration to finish before closing the app.",
                                parent=self.root)
        else:
            self.root.destroy()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("composite", nargs="?", type=Path,
                        help="Open an existing registered TIFF at startup.")
    args = parser.parse_args()
    root = tk.Tk()
    app = RegistrationApp(root)
    if args.composite is not None:
        root.after_idle(lambda: app.open_composite(args.composite))
    root.mainloop()


if __name__ == "__main__":
    main()
