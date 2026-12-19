"""
================================================================
LAUNCHER / BUILD - makes Das.exe in the project folder
================================================================
    .venv\\Scripts\\python.exe launcher\\build.py

Draws Das's icon (the same mark the window uses, ui/icons.app_icon) into
launcher/das.ico, then compiles launcher/Das.cs with the C# compiler that ships
with Windows (.NET Framework 4, csc.exe) into Das.exe beside assistant.py.
Nothing to install. Das.exe and das.ico are build output, kept out of git.
"""
import glob
import io
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
PROJECT = os.path.dirname(HERE)
ICON = os.path.join(HERE, "das.ico")
SOURCE = os.path.join(HERE, "Das.cs")
TARGET = os.path.join(PROJECT, "Das.exe")
SETUP_SOURCE = os.path.join(HERE, "Setup.cs")
SETUP_TARGET = os.path.join(PROJECT, "Setup.exe")
SIZES = (16, 20, 24, 32, 40, 48, 64, 128, 256)


def draw_icon():
    os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
    sys.path.insert(0, PROJECT)
    from PyQt6.QtCore import QBuffer, QIODevice
    from PyQt6.QtGui import QGuiApplication
    from PIL import Image
    app = QGuiApplication.instance() or QGuiApplication(sys.argv)  # noqa: F841
    from ui import icons
    icon = icons.app_icon()
    images = []
    for size in SIZES:
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        icon.pixmap(size, size).save(buffer, "PNG")
        images.append(Image.open(io.BytesIO(bytes(buffer.data()))).convert("RGBA"))
    biggest = images[-1]
    biggest.save(ICON, format="ICO", sizes=[(s, s) for s in SIZES],
                 append_images=images[:-1])
    return ICON


def compiler():
    root = os.environ.get("WINDIR", r"C:\Windows")
    found = sorted(glob.glob(os.path.join(root, "Microsoft.NET", "Framework64", "v4*", "csc.exe"))
                   + glob.glob(os.path.join(root, "Microsoft.NET", "Framework", "v4*", "csc.exe")))
    if not found:
        sys.exit("No C# compiler found: Das.exe needs the .NET Framework 4 that ships with "
                 "Windows 10 and 11.")
    return found[-1]


def compile_exe(source, target, references):
    command = [compiler(), "/nologo", "/target:winexe", "/optimize+", f"/win32icon:{ICON}"]
    command += [f"/reference:{name}" for name in references]
    command += [f"/out:{target}", source]
    result = subprocess.run(command, capture_output=True, text=True)
    if result.returncode != 0:
        sys.exit(f"The compiler refused {os.path.basename(source)}:\n{result.stdout}{result.stderr}")
    print(f"Built {target} ({os.path.getsize(target) // 1024} KB)")


def build(setup=True):
    draw_icon()
    compile_exe(SOURCE, TARGET, ["System.Windows.Forms.dll"])
    if setup:
        # Setup.exe installs Python itself, so it cannot be written in Python.
        compile_exe(SETUP_SOURCE, SETUP_TARGET,
                    ["System.Windows.Forms.dll", "System.Drawing.dll",
                     "System.IO.Compression.dll", "System.IO.Compression.FileSystem.dll"])


if __name__ == "__main__":
    build(setup="--no-setup" not in sys.argv)
