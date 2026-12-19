// ================================================================
// DAS.EXE - starts Das from the project folder
// ================================================================
// A launcher, not a bundle: it runs assistant.py with the project's own
// .venv\Scripts\pythonw.exe (no console window) and exits. Das itself, its
// plugins, models and settings stay where they are, so an edit to the code or
// an approval in the app applies the next time it starts -- nothing to rebuild.
//
// It looks for the project in the folder it sits in. Keep Das.exe in the
// project folder; to start Das from the desktop or the Start menu, make a
// shortcut to it there.
//
// Built by launcher/build.py with the C# compiler that ships with Windows.
using System;
using System.Diagnostics;
using System.IO;
using System.Reflection;
using System.Windows.Forms;

[assembly: AssemblyTitle("Das")]
[assembly: AssemblyProduct("Das")]
[assembly: AssemblyDescription("Starts Das, the desktop assistant")]
[assembly: AssemblyVersion("2.0.0.0")]

static class Launcher
{
    [STAThread]
    static int Main(string[] args)
    {
        string folder = AppDomain.CurrentDomain.BaseDirectory;
        string python = Path.Combine(folder, ".venv", "Scripts", "pythonw.exe");
        string script = Path.Combine(folder, "assistant.py");
        if (!File.Exists(script))
        {
            return Fail("Das.exe has to sit in the Das project folder, beside assistant.py.\n\n" +
                        "It is in:\n" + folder + "\n\nTo start Das from elsewhere, make a " +
                        "shortcut to Das.exe instead of moving it.");
        }
        if (!File.Exists(python))
        {
            return Fail("Das's Python environment is missing:\n" + python + "\n\n" +
                        "Set it up as SETUP.md describes, then start Das.exe again.");
        }
        try
        {
            var start = new ProcessStartInfo(python, "\"" + script + "\"");
            start.WorkingDirectory = folder;
            start.UseShellExecute = false;
            Process.Start(start);
            return 0;
        }
        catch (Exception e)
        {
            return Fail("Das could not start:\n" + e.Message);
        }
    }

    static int Fail(string message)
    {
        MessageBox.Show(message, "Das", MessageBoxButtons.OK, MessageBoxIcon.Warning);
        return 1;
    }
}
