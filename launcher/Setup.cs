// ================================================================
// SETUP.EXE - installs everything Das needs, in a window
// ================================================================
// Double-click it in the Das folder (or anywhere, when Das's code can be
// downloaded). One window, a list of steps, a progress bar:
//
//   1. Das's files       already here, or downloaded and unpacked
//   2. Python 3.13       found, or downloaded from python.org and installed for
//                        this user only (no administrator needed)
//   3. Python packages   .venv made, requirements.txt installed
//   4. Speech on the GPU the CUDA libraries, on NVIDIA PCs only
//   5. Ollama            found, or downloaded and installed quietly
//   6. The AI model      the one that fits this PC's graphics card, pulled
//                        through Ollama with real download progress
//   7. Das.exe           the launcher, plus Start menu and desktop shortcuts
//   8. First settings    the fitting preset, only if Das has no settings yet
//
// Every step looks before it acts, so running Setup again on a working install
// changes nothing, and a failed or cancelled install can simply be run again.
// It is written in C#, compiled by the compiler that ships with Windows,
// because it has to run on a PC that does not have Python yet.
//
// For testing:  Setup.exe --folder PATH --auto --no-shortcuts --close-when-done
//
// Built by launcher/build.py.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Net;
using System.Reflection;
using System.Runtime.InteropServices;
using System.Text;
using System.Text.RegularExpressions;
using System.Threading;
using System.Windows.Forms;

[assembly: AssemblyTitle("Das Setup")]
[assembly: AssemblyProduct("Das")]
[assembly: AssemblyDescription("Installs Das, the desktop assistant, and everything it needs")]
[assembly: AssemblyVersion("1.0.0.0")]

static class Program
{
    [DllImport("user32.dll")]
    static extern bool SetProcessDPIAware();

    [DllImport("dwmapi.dll")]
    public static extern int DwmSetWindowAttribute(IntPtr window, int attribute, ref int value, int size);

    [STAThread]
    static int Main(string[] args)
    {
        try { SetProcessDPIAware(); } catch { }
        Application.EnableVisualStyles();
        Application.SetCompatibleTextRenderingDefault(false);
        var form = new SetupForm(Options.Parse(args));
        Application.Run(form);
        return form.ExitCode;
    }
}

class Options
{
    public string Folder;
    public bool Auto, NoShortcuts, CloseWhenDone;

    public static Options Parse(string[] args)
    {
        var o = new Options();
        for (int i = 0; i < args.Length; i++)
        {
            string a = args[i].ToLowerInvariant();
            if (a == "--folder" && i + 1 < args.Length) o.Folder = args[++i];
            else if (a == "--auto") o.Auto = true;
            else if (a == "--no-shortcuts") o.NoShortcuts = true;
            else if (a == "--close-when-done") o.CloseWhenDone = true;
        }
        return o;
    }
}

enum Outcome { Done, Skipped, Failed }

class Step
{
    public string Title;
    public Func<Outcome> Run;
    public Label Mark, Name, State;
}

class SetupForm : Form
{
    // ---- what is downloaded, from where ------------------------------------
    const string PythonVersion = "3.13.11";
    const string PythonUrl = "https://www.python.org/ftp/python/3.13.11/python-3.13.11-amd64.exe";
    const string OllamaUrl = "https://ollama.com/download/OllamaSetup.exe";
    const string RepoZip = "https://github.com/sam33r-ghost/Das/archive/refs/heads/main.zip";
    const string OllamaApi = "http://127.0.0.1:11434";
    // Packages in a complete install (pip list), for the progress bar.
    const int ExpectedPackages = 185;

    // ---- colours: Das's Graphite theme -------------------------------------
    static readonly Color Back = Color.FromArgb(20, 21, 24);
    static readonly Color Surface = Color.FromArgb(29, 30, 35);
    static readonly Color Ink = Color.FromArgb(232, 232, 236);
    static readonly Color Muted = Color.FromArgb(150, 151, 160);
    static readonly Color Accent = Color.FromArgb(124, 140, 255);
    static readonly Color Good = Color.FromArgb(74, 222, 128);
    static readonly Color Bad = Color.FromArgb(248, 113, 113);

    public int ExitCode = 1;

    readonly Options options;
    readonly List<Step> steps = new List<Step>();
    readonly string logPath = Path.Combine(Path.GetTempPath(), "das-setup.log");
    string folder;
    string python;               // the system Python 3.13 that makes the venv
    string model;                // the Ollama model that fits this PC
    bool cuda;
    string ollama;
    volatile bool cancelled, running;
    Process current;
    Step now;
    Stopwatch clock;

    Label subtitle, where, status;
    LinkLabel change, details;
    CheckBox wantModel, wantDesktop;
    ProgressBar bar;
    TextBox log;
    Button primary, secondary;

    public SetupForm(Options options)
    {
        this.options = options;
        folder = options.Folder ?? FolderOfSetup();
        BuildWindow();
        AddSteps();
        Load += delegate        // not HandleCreated: measuring the display made the handle earlier
        {
            int dark = 1;
            try { Program.DwmSetWindowAttribute(Handle, 20, ref dark, 4); } catch { }
        };
        if (options.Auto)
            Shown += delegate { Start(); };
    }

    static string FolderOfSetup()
    {
        string here = AppDomain.CurrentDomain.BaseDirectory.TrimEnd('\\');
        if (File.Exists(Path.Combine(here, "assistant.py")))
            return here;
        return Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "Das");
    }

    // =========================================================================
    // THE WINDOW
    // =========================================================================
    void BuildWindow()
    {
        Text = "Das Setup";
        try { Icon = Icon.ExtractAssociatedIcon(Application.ExecutablePath); } catch { }
        AutoScaleDimensions = new SizeF(96F, 96F);
        AutoScaleMode = AutoScaleMode.Dpi;
        ClientSize = new Size(620, 610);
        FormBorderStyle = FormBorderStyle.FixedSingle;
        MaximizeBox = false;
        StartPosition = FormStartPosition.CenterScreen;
        BackColor = Back;
        ForeColor = Ink;
        Font = new Font("Segoe UI", 9.75F);

        var title = new Label { Text = "Das", Font = new Font("Segoe UI Semibold", 22F),
                                Location = new Point(28, 18), AutoSize = true };
        subtitle = new Label { Text = "Installs Python, Das's packages, a local AI model and the launcher.\n" +
                                      "About 5 GB to download: 10 to 20 minutes on a normal connection.",
                               ForeColor = Muted, Location = new Point(30, 68), Size = new Size(570, 46) };
        Controls.Add(subtitle);           // added first: in front of the heading's padding
        Controls.Add(title);

        where = new Label { ForeColor = Muted, Location = new Point(30, 124), Size = new Size(480, 20),
                            AutoEllipsis = true };
        change = new LinkLabel { Text = "Change", Location = new Point(540, 124), AutoSize = true,
                                 LinkColor = Accent, ActiveLinkColor = Accent };
        change.LinkClicked += delegate { PickFolder(); };
        Controls.Add(where);
        Controls.Add(change);
        ShowWhere();

        wantModel = new CheckBox { Text = "Download the local AI model that fits this PC (free, private, 2 to 6 GB)",
                                   Checked = true, Location = new Point(30, 150), AutoSize = true };
        wantDesktop = new CheckBox { Text = "Put a shortcut on the desktop", Checked = !options.NoShortcuts,
                                     Location = new Point(30, 174), AutoSize = true };
        Controls.Add(wantModel);
        Controls.Add(wantDesktop);

        var list = new Panel { BackColor = Surface, Location = new Point(28, 208), Size = new Size(564, 232) };
        Controls.Add(list);
        listPanel = list;

        status = new Label { ForeColor = Muted, Location = new Point(30, 452), Size = new Size(560, 20),
                             AutoEllipsis = true, Text = "Ready to install." };
        bar = new ProgressBar { Location = new Point(30, 476), Size = new Size(560, 8), Style = ProgressBarStyle.Continuous };
        Controls.Add(status);
        Controls.Add(bar);

        details = new LinkLabel { Text = "Show details", Location = new Point(30, 496), AutoSize = true,
                                  LinkColor = Muted, ActiveLinkColor = Ink };
        details.LinkClicked += delegate { ToggleDetails(); };
        Controls.Add(details);
        log = new TextBox { Multiline = true, ReadOnly = true, ScrollBars = ScrollBars.Vertical,
                            BackColor = Surface, ForeColor = Muted, BorderStyle = BorderStyle.None,
                            Font = new Font("Consolas", 8.5F), Location = new Point(28, 600),
                            Size = new Size(564, 150), Visible = false };
        Controls.Add(log);

        primary = MakeButton("Install", true, new Point(472, 558));
        secondary = MakeButton("Cancel", false, new Point(352, 558));
        primary.Click += delegate { OnPrimary(); };
        secondary.Click += delegate { OnSecondary(); };
        Controls.Add(primary);
        Controls.Add(secondary);
        AcceptButton = primary;

        // Laid out in 96-dpi pixels, then scaled to the display: at 125% the
        // text grew and the boxes did not, and lines were cut off.
        using (var g = CreateGraphics()) scale = g.DpiX / 96F;
        PerformAutoScale();

        FormClosing += (s, e) =>
        {
            if (!running) return;
            if (MessageBox.Show(this, "Stop the install? Run Setup again later to finish it.", "Das Setup",
                                MessageBoxButtons.YesNo, MessageBoxIcon.Question) == DialogResult.No)
                e.Cancel = true;
            else
                Cancel();
        };
    }

    Panel listPanel;
    float scale = 1F;

    int Px(int pixels) { return (int)Math.Round(pixels * scale); }

    Button MakeButton(string text, bool isPrimary, Point at)
    {
        var b = new Button { Text = text, Location = at, Size = new Size(120, 34),
                             FlatStyle = FlatStyle.Flat, Cursor = Cursors.Hand,
                             BackColor = isPrimary ? Accent : Surface,
                             ForeColor = isPrimary ? Color.FromArgb(14, 15, 20) : Ink,
                             Font = new Font("Segoe UI Semibold", 9.75F) };
        b.FlatAppearance.BorderSize = 0;
        return b;
    }

    void Lock(bool locked)
    {
        wantModel.AutoCheck = wantDesktop.AutoCheck = !locked;
        primary.Text = locked ? "Installing..." : primary.Text;
        primary.BackColor = locked ? Surface : Accent;
        primary.ForeColor = locked ? Muted : Color.FromArgb(14, 15, 20);
        primary.Cursor = locked ? Cursors.Default : Cursors.Hand;
    }

    void ShowWhere()
    {
        bool here = File.Exists(Path.Combine(folder, "assistant.py"));
        where.Text = (here ? "Installing in: " : "Installing into: ") + folder;
        change.Visible = !here && !running;
    }

    void PickFolder()
    {
        using (var dialog = new FolderBrowserDialog { Description = "Where should Das go?", SelectedPath = folder })
        {
            if (dialog.ShowDialog(this) == DialogResult.OK)
            {
                folder = Path.Combine(dialog.SelectedPath, "Das");
                ShowWhere();
            }
        }
    }

    void ToggleDetails()
    {
        log.Visible = !log.Visible;
        details.Text = log.Visible ? "Hide details" : "Show details";
        ClientSize = new Size(ClientSize.Width, Px(log.Visible ? 780 : 610));
        primary.Top = secondary.Top = Px(log.Visible ? 728 : 558);
        if (log.Visible) log.Top = Px(522);
    }

    void AddSteps()
    {
        AddStep("Das's files", GetFiles);
        AddStep("Python " + PythonVersion.Substring(0, 4), GetPython);
        AddStep("Python packages", GetPackages);
        AddStep("Speech on the graphics card", GetGpuSpeech);
        AddStep("Ollama (runs the AI model)", GetOllama);
        AddStep("The AI model", GetModel);
        AddStep("Das.exe and shortcuts", GetLauncher);
        AddStep("First settings", GetSettings);
    }

    void AddStep(string title, Func<Outcome> run)
    {
        int y = 12 + steps.Count * 27;
        var step = new Step { Title = title, Run = run };
        step.Mark = new Label { Text = "\u25CB", ForeColor = Muted, Location = new Point(14, y), Size = new Size(22, 22),
                                Font = new Font("Segoe UI Symbol", 10F) };
        step.Name = new Label { Text = title, Location = new Point(38, y + 1), Size = new Size(240, 22),
                                AutoEllipsis = true };
        step.State = new Label { ForeColor = Muted, Location = new Point(282, y + 1), Size = new Size(270, 22),
                                 TextAlign = ContentAlignment.TopRight, AutoEllipsis = true };
        listPanel.Controls.Add(step.Mark);
        listPanel.Controls.Add(step.Name);
        listPanel.Controls.Add(step.State);
        steps.Add(step);
    }

    // =========================================================================
    // RUNNING
    // =========================================================================
    void OnPrimary()
    {
        if (primary.Text == "Launch Das")
        {
            string exe = Path.Combine(folder, "Das.exe");
            if (File.Exists(exe)) Process.Start(new ProcessStartInfo(exe) { WorkingDirectory = folder });
            Close();
        }
        else if (!running)
            Start();
    }

    void OnSecondary()
    {
        if (running) Cancel();
        else Close();
    }

    void Start()
    {
        running = true;
        cancelled = false;
        ExitCode = 1;
        secondary.Text = "Cancel";
        Lock(true);
        ShowWhere();
        foreach (var s in steps) Mark(s, "\u25CB", Muted, "");
        File.WriteAllText(logPath, "Das Setup " + DateTime.Now + "\r\nFolder: " + folder + "\r\n");
        clock = Stopwatch.StartNew();
        new Thread(RunAll) { IsBackground = true }.Start();
    }

    void Cancel()
    {
        cancelled = true;
        Status("Stopping...", -1);
        var p = current;
        if (p != null)
        {
            try { RunHidden("taskkill", "/PID " + p.Id + " /T /F"); } catch { }
        }
    }

    void RunAll()
    {
        int failed = 0;
        foreach (var step in steps)
        {
            if (cancelled) break;
            now = step;
            Mark(step, "\u25D4", Accent, "working...");
            Log("== " + step.Title);
            Outcome outcome;
            string note = "";
            try
            {
                outcome = step.Run();
                note = step.State.Tag as string ?? "";
            }
            catch (Exception e)
            {
                outcome = Outcome.Failed;
                note = e.Message;
                Log("error: " + e);
            }
            if (cancelled && outcome != Outcome.Done) { Mark(step, "\u2013", Muted, "stopped"); break; }
            if (outcome == Outcome.Done) Mark(step, "\u2713", Good, note);
            else if (outcome == Outcome.Skipped) Mark(step, "\u2013", Muted, note);
            else
            {
                Mark(step, "\u2715", Bad, note);
                failed++;
                Log("failed: " + note);
                break;                      // later steps need this one
            }
        }
        Finish(failed == 0 && !cancelled);
    }

    void Finish(bool ok)
    {
        long seconds = clock.ElapsedMilliseconds / 1000;
        string took = seconds >= 60 ? (seconds / 60) + " min " + (seconds % 60) + " s" : seconds + " s";
        Log(ok ? "finished in " + took : "stopped after " + took);
        UI(delegate
        {
            running = false;
            ExitCode = ok ? 0 : 1;
            bar.Style = ProgressBarStyle.Continuous;
            if (ok) bar.Value = 100;
            if (ok)
            {
                status.Text = "Das is installed (" + took + "). Start it from Das.exe or the Start menu.";
                status.ForeColor = Good;
                primary.Text = "Launch Das";
                secondary.Text = "Close";
            }
            else
            {
                status.Text = cancelled ? "Stopped. Run Setup again to carry on where it left off."
                                        : "Something went wrong: see the details. Run Setup again once it is fixed.";
                status.ForeColor = cancelled ? Muted : Bad;
                primary.Text = "Try again";
                secondary.Text = "Close";
                if (!cancelled && !log.Visible) ToggleDetails();
            }
            Lock(false);
            ShowWhere();
            if (options.CloseWhenDone) Close();
        });
    }

    // =========================================================================
    // THE STEPS
    // =========================================================================
    Outcome GetFiles()
    {
        if (File.Exists(Path.Combine(folder, "assistant.py")))
            return Note("already here");
        Directory.CreateDirectory(folder);
        string zip = Path.Combine(Path.GetTempPath(), "das-code.zip");
        if (!Download(RepoZip, zip, "Downloading Das"))
            return Fail("could not download Das -- put Setup.exe in the Das folder and run it there");
        string unpacked = Path.Combine(Path.GetTempPath(), "das-code");
        if (Directory.Exists(unpacked)) Directory.Delete(unpacked, true);
        Status("Unpacking Das", -1);
        ZipFile.ExtractToDirectory(zip, unpacked);
        string top = Directory.GetDirectories(unpacked)[0];
        foreach (string path in Directory.GetFileSystemEntries(top))
        {
            string target = Path.Combine(folder, Path.GetFileName(path));
            if (Directory.Exists(path)) Directory.Move(path, target);
            else File.Copy(path, target, true);
        }
        Directory.Delete(unpacked, true);
        File.Delete(zip);
        return Note("downloaded");
    }

    Outcome GetPython()
    {
        if (File.Exists(VenvPython()))
        {
            python = VenvPython();
            return Note("already set up");
        }
        python = FindPython313();
        if (python != null)
            return Note("found");
        string installer = Path.Combine(Path.GetTempPath(), "python-" + PythonVersion + "-amd64.exe");
        if (!Download(PythonUrl, installer, "Downloading Python " + PythonVersion))
            return Fail("could not download Python from python.org");
        Status("Installing Python " + PythonVersion + " for this user", -1);
        int code = Run(installer, "/quiet InstallAllUsers=0 PrependPath=0 Include_launcher=0 " +
                                  "Include_test=0 Include_doc=0 Shortcuts=0 Include_tcltk=1", null, null);
        try { File.Delete(installer); } catch { }
        python = FindPython313();
        if (code != 0 || python == null)
            return Fail("the Python installer did not finish (code " + code + ")");
        return Note("installed " + PythonVersion);
    }

    Outcome GetPackages()
    {
        if (!File.Exists(VenvPython()))
        {
            Status("Making Das's own Python environment", -1);
            if (Run(python, "-m venv .venv", folder, null) != 0 || !File.Exists(VenvPython()))
                return Fail("could not make .venv");
        }
        Status("Updating pip", -1);
        Run(VenvPython(), "-m pip install --upgrade pip --progress-bar off", folder, null);
        int seen = 0;
        int code = Run(VenvPython(), "-m pip install -r requirements.txt --progress-bar off", folder, line =>
        {
            Match m = Regex.Match(line, @"^(?:Collecting|Requirement already satisfied:)\s+([A-Za-z0-9_.\-]+)");
            if (m.Success)
            {
                seen++;
                Status("Getting " + m.Groups[1].Value + "  (" + seen + " packages)",
                       Math.Min(85, seen * 85 / ExpectedPackages));
            }
            else if (line.StartsWith("Installing collected packages"))
                Status("Installing the packages -- the longest part, a few minutes", 90);
        });
        if (cancelled) return Outcome.Failed;
        if (code != 0) return Fail("pip could not install requirements.txt");
        return Note(seen + " packages");
    }

    Outcome GetGpuSpeech()
    {
        Status("Looking at this PC", -1);
        string json = Capture(VenvPython(), "setup_das.py --recommend", folder);
        Log(json);
        model = JsonText(json, "model");
        cuda = json.Contains("\"cuda\": true");
        string pc = JsonText(json, "pc");
        if (pc != null)
        {
            // "GPU · 6 GB VRAM · 15.4 GB RAM · 16 CPU threads": the graphics card is what
            // decides the preset, and the whole line did not fit.
            string[] parts = pc.Split(new[] { " \u00b7 " }, StringSplitOptions.None);
            string card = string.Join(" \u00b7 ", parts, 0, Math.Min(2, parts.Length));
            UI(delegate { subtitle.Text = "This PC: " + card + "\nPreset: " + (JsonText(json, "label") ?? "?") +
                                          ", chosen for this graphics card"; });
        }
        if (!cuda)
            return Skip("no NVIDIA graphics card");
        if (Run(VenvPython(), "-c \"import nvidia.cublas\"", folder, null) == 0)
            return Note("already there");
        Status("Downloading the CUDA libraries (about 1 GB)", -1);
        int code = Run(VenvPython(), "-m pip install nvidia-cublas-cu12 \"nvidia-cudnn-cu12==9.*\" --progress-bar off",
                       folder, line =>
                       {
                           if (line.StartsWith("Collecting") || line.StartsWith("Downloading"))
                               Status(line.Trim(), -1);
                       });
        if (cancelled) return Outcome.Failed;
        // Not fatal: speech recognition still works, on the processor.
        return code == 0 ? Note("about 20x faster") : Skip("could not install: speech runs on the CPU");
    }

    Outcome GetOllama()
    {
        if (!Wanted()) return Skip("no local model chosen");
        ollama = FindOllama();
        if (ollama == null)
        {
            string installer = Path.Combine(Path.GetTempPath(), "OllamaSetup.exe");
            if (!Download(OllamaUrl, installer, "Downloading Ollama"))
                return Fail("could not download Ollama from ollama.com");
            Status("Installing Ollama", -1);
            Run(installer, "/VERYSILENT /SUPPRESSMSGBOXES /NORESTART", null, null);
            try { File.Delete(installer); } catch { }
            ollama = FindOllama();
            if (ollama == null) return Fail("the Ollama installer did not finish");
        }
        if (OllamaUp()) return Note("running");
        Status("Starting Ollama", -1);
        string app = Path.Combine(Path.GetDirectoryName(ollama), "ollama app.exe");
        try
        {
            if (File.Exists(app)) Process.Start(new ProcessStartInfo(app) { UseShellExecute = true });
            else Process.Start(new ProcessStartInfo(ollama, "serve") { UseShellExecute = false, CreateNoWindow = true });
        }
        catch (Exception e) { Log("could not start Ollama: " + e.Message); }
        for (int i = 0; i < 40 && !cancelled; i++)
        {
            if (OllamaUp()) return Note("installed and running");
            Thread.Sleep(500);
        }
        return Fail("Ollama did not start -- start it from the Start menu, then run Setup again");
    }

    Outcome GetModel()
    {
        if (!Wanted()) return Skip("not chosen");
        if (model == null) return Skip("this PC suits a cloud model");
        if (OllamaModels().Contains("\"" + model + "\""))
            return Note(model + ", already there");
        var request = (HttpWebRequest)WebRequest.Create(OllamaApi + "/api/pull");
        request.Method = "POST";
        request.ContentType = "application/json";
        request.Timeout = Timeout.Infinite;
        request.ReadWriteTimeout = 10 * 60 * 1000;
        byte[] body = Encoding.UTF8.GetBytes("{\"model\": \"" + model + "\", \"stream\": true}");
        using (var stream = request.GetRequestStream()) stream.Write(body, 0, body.Length);
        using (var response = request.GetResponse())
        using (var reader = new StreamReader(response.GetResponseStream()))
        {
            string line;
            while ((line = reader.ReadLine()) != null)
            {
                if (cancelled) return Outcome.Failed;
                string error = JsonText(line, "error");
                if (error != null) return Fail("Ollama: " + error);
                string state = JsonText(line, "status") ?? "";
                long total = JsonNumber(line, "total"), done = JsonNumber(line, "completed");
                if (total > 0)
                    Status("Downloading " + model + " -- " + Amount(done) + " of " + Amount(total), (int)(done * 100 / total));
                else
                    Status(model + ": " + state, -1);
                if (state == "success") return Note(model);
            }
        }
        return Fail("the download of " + model + " stopped before the end");
    }

    Outcome GetLauncher()
    {
        if (!File.Exists(Path.Combine(folder, "Das.exe")))
        {
            Status("Building Das.exe", -1);
            if (Run(VenvPython(), "launcher\\build.py --no-setup", folder, null) != 0)
                return Fail("could not build Das.exe");
        }
        if (options.NoShortcuts) return Note("Das.exe");
        string exe = Path.Combine(folder, "Das.exe");
        Shortcut(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.Programs), "Das.lnk"), exe);
        bool desktop = false;
        UI(delegate { desktop = wantDesktop.Checked; });
        if (desktop)
            Shortcut(Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.DesktopDirectory), "Das.lnk"), exe);
        return Note(desktop ? "Start menu and desktop" : "Start menu");
    }

    Outcome GetSettings()
    {
        if (File.Exists(Path.Combine(folder, "config", "settings.json")))
            return Note("kept as they are");
        if (Run(VenvPython(), "setup_das.py --settings", folder, null) != 0)
            return Skip("pick a preset on the Models page");
        return Note("preset for this PC");
    }

    // =========================================================================
    // HELPERS
    // =========================================================================
    string VenvPython() { return Path.Combine(folder, ".venv", "Scripts", "python.exe"); }

    bool Wanted()
    {
        bool yes = true;
        UI(delegate { yes = wantModel.Checked; });
        return yes;
    }

    string FindPython313()
    {
        string[] places =
        {
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Python\Python313\python.exe"),
            Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.ProgramFiles), @"Python313\python.exe"),
        };
        foreach (string place in places)
            if (File.Exists(place)) return place;
        try
        {
            string found = Capture("py", "-3.13 -c \"import sys; print(sys.executable)\"", null).Trim();
            if (found.Length > 0 && File.Exists(found)) return found;
        }
        catch { }
        return null;
    }

    string FindOllama()
    {
        string place = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                                    @"Programs\Ollama\ollama.exe");
        if (File.Exists(place)) return place;
        try
        {
            string found = Capture("where", "ollama", null).Split('\n')[0].Trim();
            if (found.Length > 0 && File.Exists(found)) return found;
        }
        catch { }
        return null;
    }

    bool OllamaUp() { return OllamaModels() != null; }

    string OllamaModels()
    {
        try
        {
            var request = (HttpWebRequest)WebRequest.Create(OllamaApi + "/api/tags");
            request.Timeout = 2000;
            using (var response = request.GetResponse())
            using (var reader = new StreamReader(response.GetResponseStream()))
                return reader.ReadToEnd();
        }
        catch { return null; }
    }

    bool Download(string url, string path, string what)
    {
        ServicePointManager.SecurityProtocol = (SecurityProtocolType)3072;   // TLS 1.2
        string part = path + ".part";
        try
        {
            var request = (HttpWebRequest)WebRequest.Create(url);
            request.UserAgent = "DasSetup/1.0";
            using (var response = (HttpWebResponse)request.GetResponse())
            using (var input = response.GetResponseStream())
            using (var output = File.Create(part))
            {
                long total = response.ContentLength, done = 0, shown = 0;
                var buffer = new byte[81920];
                var timer = Stopwatch.StartNew();
                int n;
                while ((n = input.Read(buffer, 0, buffer.Length)) > 0)
                {
                    if (cancelled) return false;
                    output.Write(buffer, 0, n);
                    done += n;
                    if (timer.ElapsedMilliseconds - shown > 150)
                    {
                        shown = timer.ElapsedMilliseconds;
                        Status(what + " -- " + Amount(done) + (total > 0 ? " of " + Amount(total) : ""),
                               total > 0 ? (int)(done * 100 / total) : -1);
                    }
                }
            }
            if (File.Exists(path)) File.Delete(path);
            File.Move(part, path);
            Log("downloaded " + url);
            return true;
        }
        catch (Exception e)
        {
            Log("download failed: " + url + ": " + e.Message);
            return false;
        }
        finally
        {
            try { if (File.Exists(part)) File.Delete(part); } catch { }
        }
    }

    int Run(string exe, string arguments, string cwd, Action<string> onLine)
    {
        if (cancelled) return -1;
        Log("> " + exe + " " + arguments);
        var info = new ProcessStartInfo(exe, arguments)
        {
            UseShellExecute = false, CreateNoWindow = true,
            RedirectStandardOutput = true, RedirectStandardError = true,
            StandardOutputEncoding = Encoding.UTF8, StandardErrorEncoding = Encoding.UTF8,
            WorkingDirectory = cwd ?? Path.GetTempPath(),
        };
        info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        info.EnvironmentVariables["PYTHONUNBUFFERED"] = "1";
        info.EnvironmentVariables["PIP_DISABLE_PIP_VERSION_CHECK"] = "1";
        using (var p = new Process { StartInfo = info })
        {
            DataReceivedEventHandler handler = (s, e) =>
            {
                if (e.Data == null) return;
                Log(e.Data);
                if (onLine != null) onLine(e.Data);
            };
            p.OutputDataReceived += handler;
            p.ErrorDataReceived += handler;
            p.Start();
            current = p;
            p.BeginOutputReadLine();
            p.BeginErrorReadLine();
            p.WaitForExit();
            current = null;
            return cancelled ? -1 : p.ExitCode;
        }
    }

    static string Capture(string exe, string arguments, string cwd)
    {
        var info = new ProcessStartInfo(exe, arguments)
        {
            UseShellExecute = false, CreateNoWindow = true, RedirectStandardOutput = true,
            RedirectStandardError = true, StandardOutputEncoding = Encoding.UTF8,
            WorkingDirectory = cwd ?? Path.GetTempPath(),
        };
        info.EnvironmentVariables["PYTHONIOENCODING"] = "utf-8";
        using (var p = Process.Start(info))
        {
            p.ErrorDataReceived += delegate { };
            p.BeginErrorReadLine();
            string output = p.StandardOutput.ReadToEnd();
            p.WaitForExit(60000);
            // The JSON line, without the log lines Das prints while it loads.
            foreach (string line in output.Split('\n'))
                if (line.TrimStart().StartsWith("{")) return line.Trim();
            return output;
        }
    }

    static void RunHidden(string exe, string arguments)
    {
        using (var p = Process.Start(new ProcessStartInfo(exe, arguments) { UseShellExecute = false, CreateNoWindow = true }))
            p.WaitForExit(10000);
    }

    static void Shortcut(string link, string target)
    {
        Type shellType = Type.GetTypeFromProgID("WScript.Shell");
        object shell = Activator.CreateInstance(shellType);
        object shortcut = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { link });
        Type t = shortcut.GetType();
        t.InvokeMember("TargetPath", BindingFlags.SetProperty, null, shortcut, new object[] { target });
        t.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, shortcut, new object[] { Path.GetDirectoryName(target) });
        t.InvokeMember("IconLocation", BindingFlags.SetProperty, null, shortcut, new object[] { target + ",0" });
        t.InvokeMember("Description", BindingFlags.SetProperty, null, shortcut, new object[] { "Das, the desktop assistant" });
        t.InvokeMember("Save", BindingFlags.InvokeMethod, null, shortcut, null);
    }

    static string JsonText(string json, string key)
    {
        Match m = Regex.Match(json ?? "", "\"" + key + "\"\\s*:\\s*\"((?:[^\"\\\\]|\\\\.)*)\"");
        return m.Success ? Regex.Unescape(m.Groups[1].Value) : null;
    }

    static long JsonNumber(string json, string key)
    {
        Match m = Regex.Match(json ?? "", "\"" + key + "\"\\s*:\\s*(\\d+)");
        return m.Success ? long.Parse(m.Groups[1].Value) : 0;
    }

    static string Amount(long bytes)
    {
        if (bytes >= 1L << 30) return (bytes / (double)(1L << 30)).ToString("0.0") + " GB";
        return (bytes / (double)(1L << 20)).ToString("0") + " MB";
    }

    Outcome Note(string text) { now.State.Tag = text; return Outcome.Done; }
    Outcome Skip(string text) { now.State.Tag = text; return Outcome.Skipped; }
    Outcome Fail(string text) { now.State.Tag = text; return Outcome.Failed; }

    void Mark(Step step, string mark, Color colour, string text)
    {
        UI(delegate
        {
            step.Mark.Text = mark;
            step.Mark.ForeColor = colour;
            step.State.Text = text;
            step.State.ForeColor = colour == Bad ? Bad : Muted;
            step.Name.ForeColor = colour == Muted && mark == "\u25CB" ? Ink : (colour == Bad ? Bad : Ink);
        });
    }

    void Status(string text, int percent)
    {
        UI(delegate
        {
            status.Text = text;
            status.ForeColor = Muted;
            if (percent < 0)
            {
                if (bar.Style != ProgressBarStyle.Marquee) bar.Style = ProgressBarStyle.Marquee;
            }
            else
            {
                if (bar.Style != ProgressBarStyle.Continuous) bar.Style = ProgressBarStyle.Continuous;
                bar.Value = Math.Max(0, Math.Min(100, percent));
            }
        });
    }

    readonly object logLock = new object();

    void Log(string line)
    {
        lock (logLock)
        {
            try { File.AppendAllText(logPath, line + "\r\n"); } catch { }
        }
        UI(delegate
        {
            if (log.TextLength > 200000) log.Text = log.Text.Substring(100000);
            log.AppendText(line + "\r\n");
        });
    }

    void UI(MethodInvoker action)
    {
        if (IsDisposed) return;
        if (InvokeRequired)
        {
            try { Invoke(action); } catch (ObjectDisposedException) { } catch (InvalidOperationException) { }
        }
        else action();
    }
}
