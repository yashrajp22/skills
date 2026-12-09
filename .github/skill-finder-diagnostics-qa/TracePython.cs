using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Text;

// Instrument interpreter selections in a fully synthetic test PATH. Keep stdin/stdout/stderr inherited.
class TracePython {
    static string Quote(string value) {
        var result = new StringBuilder("\"");
        int slashes = 0;
        foreach (char ch in value) {
            if (ch == '\\') { slashes++; continue; }
            if (ch == '"') result.Append('\\', 2 * slashes + 1); else result.Append('\\', slashes);
            result.Append(ch); slashes = 0;
        }
        return result.Append('\\', 2 * slashes).Append('"').ToString();
    }
    static int Main(string[] args) {
        var exe = Environment.GetEnvironmentVariable("SF_REAL_PYTHON");
        var argv = new List<string>(args);
        File.AppendAllText(Environment.GetEnvironmentVariable("SF_PY_TRACE"),
                           Path.GetFileName(Environment.GetCommandLineArgs()[0])+" "+String.Join(" ",args)+"\n");
        if (Path.GetFileName(Environment.GetCommandLineArgs()[0]).Equals("nvidia-smi.exe",StringComparison.OrdinalIgnoreCase)) return 75;
        if (argv.Count>0 && argv[0]=="-3") argv.RemoveAt(0);
        if (Environment.GetEnvironmentVariable("SF_FAKE_UNSUPPORTED")=="1") return 103;
        var child = new ProcessStartInfo(exe, String.Join(" ",argv.ConvertAll(Quote).ToArray()));
        child.UseShellExecute=false;
        using(var proc=Process.Start(child)) {proc.WaitForExit();return proc.ExitCode;}
    }
}
