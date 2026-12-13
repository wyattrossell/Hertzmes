// Hertzmes-Setup.exe: the Windows installer. Built by devtools/build_setup.py with the C# compiler
// that is part of Windows (.NET Framework 4), then the files to install are added to its end as one
// zip followed by eight bytes giving the zip's length.
//
// What it does: unpacks into %LOCALAPPDATA%\Programs\Hertzmes (this user only, no administrator
// rights), makes the desktop and Start menu icons, and adds the entry under Settings > Apps.
// The station's own data (%APPDATA%\Hertzmes) is never touched.
//
// For tests: HERTZMES_INSTALL_DIR (another place), HERTZMES_NO_SHORTCUT (no icons, no Apps entry),
// HERTZMES_QUIET (no windows; the exit code says how it went: 0 good, 1 not).

using System;
using System.Diagnostics;
using System.Drawing;
using System.IO;
using System.IO.Compression;
using System.Reflection;
using System.Threading;
using System.Windows.Forms;
using Microsoft.Win32;

[assembly: AssemblyTitle("Hertzmes Setup")]
[assembly: AssemblyProduct("Hertzmes")]

/// A window onto part of a file, so the zip at the end of this program can be read as a zip.
class Part : Stream
{
    readonly Stream s; readonly long start, length; long pos;
    public Part(Stream s, long start, long length) { this.s = s; this.start = start; this.length = length; }
    public override bool CanRead { get { return true; } }
    public override bool CanSeek { get { return true; } }
    public override bool CanWrite { get { return false; } }
    public override long Length { get { return length; } }
    public override long Position { get { return pos; } set { pos = value; } }
    public override void Flush() { }
    public override int Read(byte[] buffer, int offset, int count)
    {
        if (pos >= length) return 0;
        if (count > length - pos) count = (int)(length - pos);
        s.Position = start + pos;
        int n = s.Read(buffer, offset, count);
        pos += n;
        return n;
    }
    public override long Seek(long offset, SeekOrigin origin)
    {
        pos = origin == SeekOrigin.Begin ? offset : origin == SeekOrigin.Current ? pos + offset : length + offset;
        return pos;
    }
    public override void SetLength(long value) { throw new NotSupportedException(); }
    public override void Write(byte[] buffer, int offset, int count) { throw new NotSupportedException(); }
}

static class Setup
{
    const string Version = "@VERSION@";
    static readonly string[] Parts = { "python", "app", "site-packages" };
    static bool quiet, noShortcut;
    static string dest;
    static Form form; static ProgressBar bar; static Label line;
    static string failure;

    [STAThread]
    static int Main()
    {
        quiet = !string.IsNullOrEmpty(Environment.GetEnvironmentVariable("HERTZMES_QUIET"));
        noShortcut = !string.IsNullOrEmpty(Environment.GetEnvironmentVariable("HERTZMES_NO_SHORTCUT"));
        dest = Environment.GetEnvironmentVariable("HERTZMES_INSTALL_DIR");
        if (string.IsNullOrEmpty(dest))
            dest = Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), @"Programs\Hertzmes");
        if (quiet)
        {
            try { Install(null); return 0; }
            catch (Exception e) { Console.Error.WriteLine(e.Message); return 1; }
        }
        Application.EnableVisualStyles();
        if (MessageBox.Show("Install Hertzmes " + Version + " for this user?\n\nIt goes in:\n" + dest +
                            "\n\nNothing is downloaded. Your log, radios and settings are not touched.",
                            "Hertzmes Setup", MessageBoxButtons.OKCancel, MessageBoxIcon.Question) != DialogResult.OK)
            return 2;
        form = new Form();
        form.Text = "Hertzmes Setup";
        form.ClientSize = new Size(440, 96);
        form.FormBorderStyle = FormBorderStyle.FixedDialog;
        form.MaximizeBox = false; form.MinimizeBox = false; form.ControlBox = false;
        form.StartPosition = FormStartPosition.CenterScreen;
        try { form.Icon = Icon.ExtractAssociatedIcon(Assembly.GetExecutingAssembly().Location); } catch (Exception) { }
        line = new Label(); line.SetBounds(16, 14, 408, 22); line.Text = "Installing Hertzmes " + Version + " ...";
        bar = new ProgressBar(); bar.SetBounds(16, 44, 408, 24); bar.Maximum = 1000;
        form.Controls.Add(line); form.Controls.Add(bar);
        form.Shown += delegate
        {
            Thread t = new Thread(delegate ()
            {
                try { Install(delegate (int done, int all) { form.BeginInvoke((MethodInvoker)delegate { bar.Value = Math.Min(1000, (int)(1000L * done / Math.Max(1, all))); }); }); }
                catch (Exception e) { failure = e.Message; }
                form.BeginInvoke((MethodInvoker)delegate { form.Close(); });
            });
            t.IsBackground = true;
            t.Start();
        };
        Application.Run(form);
        if (failure != null)
        {
            MessageBox.Show("Hertzmes could not be installed:\n\n" + failure, "Hertzmes Setup", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return 1;
        }
        if (MessageBox.Show("Hertzmes " + Version + " is installed.\n\nStart it with the Hertzmes icon on the desktop or in the Start menu.\n\nStart it now?",
                            "Hertzmes Setup", MessageBoxButtons.YesNo, MessageBoxIcon.Information) == DialogResult.Yes)
        {
            ProcessStartInfo go = new ProcessStartInfo(Path.Combine(dest, @"python\pythonw.exe"), "\"" + Path.Combine(dest, @"app\hertzmes_start.pyw") + "\"");
            go.WorkingDirectory = Path.Combine(dest, "app");
            go.UseShellExecute = false;
            Process.Start(go);
        }
        return 0;
    }

    delegate void Progress(int done, int all);

    static void Install(Progress progress)
    {
        string me = Assembly.GetExecutingAssembly().Location;
        using (FileStream f = new FileStream(me, FileMode.Open, FileAccess.Read, FileShare.Read))
        {
            if (f.Length < 16) throw new Exception("this Setup file holds nothing to install");
            byte[] tail = new byte[8];
            f.Position = f.Length - 8;
            f.Read(tail, 0, 8);
            long size = BitConverter.ToInt64(tail, 0);
            if (size <= 0 || size > f.Length - 8) throw new Exception("this Setup file is not whole (download it again)");
            Directory.CreateDirectory(dest);
            foreach (string p in Parts)
            {
                string old = Path.Combine(dest, p);
                if (Directory.Exists(old))
                {
                    try { Directory.Delete(old, true); }
                    catch (Exception) { throw new Exception("Hertzmes seems to be running. Close it and run Setup again."); }
                }
            }
            string root = Path.GetFullPath(dest).TrimEnd('\\') + "\\";
            using (ZipArchive zip = new ZipArchive(new Part(f, f.Length - 8 - size, size), ZipArchiveMode.Read))
            {
                int all = zip.Entries.Count, done = 0;
                foreach (ZipArchiveEntry e in zip.Entries)
                {
                    string to = Path.GetFullPath(Path.Combine(dest, e.FullName));
                    if (!to.StartsWith(root, StringComparison.OrdinalIgnoreCase)) throw new Exception("a file in this Setup has a bad name");
                    if (e.FullName.EndsWith("/")) Directory.CreateDirectory(to);
                    else
                    {
                        Directory.CreateDirectory(Path.GetDirectoryName(to));
                        e.ExtractToFile(to, true);
                    }
                    done++;
                    if (progress != null && done % 25 == 0) progress(done, all);
                }
            }
        }
        string pyw = Path.Combine(dest, @"python\pythonw.exe");
        string start = Path.Combine(dest, @"app\hertzmes_start.pyw");
        string ico = Path.Combine(dest, @"app\hertzmes\art\hertzmes.ico");
        if (!File.Exists(pyw) || !File.Exists(start)) throw new Exception("the installed files are not complete");
        if (noShortcut) return;
        Type shellType = Type.GetTypeFromProgID("WScript.Shell");
        object shell = Activator.CreateInstance(shellType);
        foreach (Environment.SpecialFolder where in new Environment.SpecialFolder[] { Environment.SpecialFolder.DesktopDirectory, Environment.SpecialFolder.Programs })
        {
            string lnk = Path.Combine(Environment.GetFolderPath(where), "Hertzmes.lnk");
            object s = shellType.InvokeMember("CreateShortcut", BindingFlags.InvokeMethod, null, shell, new object[] { lnk });
            Type st = s.GetType();
            st.InvokeMember("TargetPath", BindingFlags.SetProperty, null, s, new object[] { pyw });
            st.InvokeMember("Arguments", BindingFlags.SetProperty, null, s, new object[] { "\"" + start + "\"" });
            st.InvokeMember("WorkingDirectory", BindingFlags.SetProperty, null, s, new object[] { Path.Combine(dest, "app") });
            st.InvokeMember("IconLocation", BindingFlags.SetProperty, null, s, new object[] { ico });
            st.InvokeMember("Description", BindingFlags.SetProperty, null, s, new object[] { "Hertzmes ham radio station" });
            st.InvokeMember("Save", BindingFlags.InvokeMethod, null, s, null);
        }
        using (RegistryKey k = Registry.CurrentUser.CreateSubKey(@"Software\Microsoft\Windows\CurrentVersion\Uninstall\Hertzmes"))
        {
            k.SetValue("DisplayName", "Hertzmes");
            k.SetValue("DisplayVersion", Version);
            k.SetValue("DisplayIcon", ico);
            k.SetValue("InstallLocation", dest);
            k.SetValue("UninstallString", "powershell.exe -NoProfile -ExecutionPolicy Bypass -File \"" + Path.Combine(dest, "uninstall.ps1") + "\"");
            k.SetValue("NoModify", 1, RegistryValueKind.DWord);
            k.SetValue("NoRepair", 1, RegistryValueKind.DWord);
        }
    }
}
