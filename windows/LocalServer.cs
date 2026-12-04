using System.Diagnostics;
using System.Net;
using System.Net.Http;
using System.Reflection;
using System.Security.Cryptography;
using System.Text.Json;

namespace LitLib;

internal sealed class LocalServer(string home, int port) : IDisposable
{
    private readonly string runtime = Path.Combine(home, "runtime", Guid.NewGuid().ToString("N"));
    private Process? process;
    private StreamWriter? log;
    public Uri? BaseUrl { get; private set; }
    /// Per-launch secret: only this app's pages may change AI settings or run model calls (server checks X-Litlib-AI).
    public string UiSecret { get; } = Convert.ToHexString(RandomNumberGenerator.GetBytes(24));
    public int ProcessId => process?.Id ?? 0;
    public string LogPath => Path.Combine(home, "litlib.log");
    public static string Executable => Path.Combine(AppContext.BaseDirectory, "backend", "litlib-server.exe");

    public static ProcessStartInfo Backend(string home)
    {
        var start = new ProcessStartInfo(Executable) { UseShellExecute = false, CreateNoWindow = true };
        foreach (var key in start.Environment.Keys.Where(k => k.StartsWith("LITLIB_", StringComparison.OrdinalIgnoreCase)).ToArray())
            start.Environment.Remove(key);
        start.Environment["LITLIB_DATA"] = home;
        start.Environment["PYTHONIOENCODING"] = "utf-8";
        start.Environment["PYTHONUNBUFFERED"] = "1";
        return start;
    }

    public async Task StartAsync(CancellationToken cancellation)
    {
        Directory.CreateDirectory(runtime);
        var ready = Path.Combine(runtime, "ready.json");
        log = new StreamWriter(LogPath, append: true) { AutoFlush = true };
        var start = Backend(home);
        start.RedirectStandardError = start.RedirectStandardOutput = true;
        start.StandardOutputEncoding = start.StandardErrorEncoding = System.Text.Encoding.UTF8;
        start.Environment["LITLIB_HOST"] = "127.0.0.1";
        start.Environment["LITLIB_PORT"] = port.ToString(System.Globalization.CultureInfo.InvariantCulture);
        start.Environment["LITLIB_READY_FILE"] = ready;
        start.Environment["LITLIB_STOP_FILE"] = Path.Combine(runtime, "stop");
        start.Environment["LITLIB_PARENT_PID"] = Environment.ProcessId.ToString(System.Globalization.CultureInfo.InvariantCulture);
        start.Environment["LITLIB_UI_SECRET"] = UiSecret;
        process = new Process { StartInfo = start };
        process.ErrorDataReceived += (_, e) => WriteLog(e.Data);
        process.OutputDataReceived += (_, e) => WriteLog(e.Data);
        if (!process.Start()) throw new InvalidOperationException("无法启动本地服务。");
        process.BeginErrorReadLine();
        process.BeginOutputReadLine();
        using var startup = CancellationTokenSource.CreateLinkedTokenSource(cancellation);
        startup.CancelAfter(TimeSpan.FromSeconds(15));
        while (!File.Exists(ready))
        {
            if (process.HasExited) throw new InvalidOperationException("本地服务启动失败。请检查 8787 端口和日志。");
            await Task.Delay(80, startup.Token);
        }
        using var record = JsonDocument.Parse(await File.ReadAllTextAsync(ready, startup.Token));
        int actual = record.RootElement.GetProperty("port").GetInt32();
        if (record.RootElement.GetProperty("pid").GetInt32() != process.Id || actual < 1 || (port != 0 && actual != port))
            throw new InvalidOperationException("无法确认本地服务的身份。");
        BaseUrl = new Uri($"http://127.0.0.1:{actual}/");
        using var http = new HttpClient(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false });
        using var response = await http.GetAsync(new Uri(BaseUrl, "api/rev"), startup.Token);
        response.EnsureSuccessStatusCode();
    }

    private void WriteLog(string? line)
    {
        lock (this) { if (line is not null) log?.WriteLine(line); }
    }

    public void Dispose()
    {
        try
        {
            if (process is { } child)
            {
                if (!child.HasExited)
                {
                    File.WriteAllText(Path.Combine(runtime, "stop"), "stop");
                    if (!child.WaitForExit(3500)) { child.Kill(); child.WaitForExit(1500); }
                }
                child.Dispose();
            }
        }
        catch (InvalidOperationException) { } // No child was started.
        finally
        {
            lock (this) { log?.Dispose(); log = null; }
            try { Directory.Delete(runtime, recursive: true); } catch (IOException) { } catch (UnauthorizedAccessException) { }
        }
    }
}

internal static class Updates
{
    private const string Releases = "https://github.com/YizhouLouisLu/litlib-app/releases";
    private const string TagPrefix = "/YizhouLouisLu/litlib-app/releases/tag/";
    public static Version Installed => Assembly.GetExecutingAssembly().GetName().Version ?? new Version(0, 0, 0);

    internal static (Version Version, Uri Page)? Parse(HttpStatusCode code, Uri? redirect)
    {
        if (code is not (HttpStatusCode.Moved or HttpStatusCode.Found or HttpStatusCode.SeeOther or HttpStatusCode.TemporaryRedirect or HttpStatusCode.PermanentRedirect) || redirect is null)
            throw new HttpRequestException("GitHub 未返回正式发布的跳转地址。");
        var link = new Uri(new Uri(Releases + "/latest"), redirect);
        if (link.Scheme != "https" || link.Host != "github.com" || !link.IsDefaultPort || link.UserInfo.Length != 0 || link.Query.Length != 0 || link.Fragment.Length != 0)
            throw new InvalidDataException("GitHub 返回了意外的发布地址。");
        if (link.AbsolutePath.TrimEnd('/') == "/YizhouLouisLu/litlib-app/releases") return null;
        if (!link.AbsolutePath.StartsWith(TagPrefix, StringComparison.Ordinal)) throw new InvalidDataException("发布不属于本仓库。");
        var tag = link.AbsolutePath[TagPrefix.Length..];
        if (!System.Text.RegularExpressions.Regex.IsMatch(tag, @"\Av?[0-9]+\.[0-9]+(?:\.[0-9]+)?(?:-[a-zA-Z0-9.-]+)?\z"))
            throw new InvalidDataException("发布版本号无效。");
        if (tag.Contains('-')) return null;
        var v = Version.Parse(tag.TrimStart('v'));
        return (new Version(v.Major, v.Minor, Math.Max(0, v.Build), 0), new Uri(Releases + "/tag/" + tag));
    }

    public static async Task<(Version Version, Uri Page)?> Latest()
    {
        using var client = new HttpClient(new HttpClientHandler { AllowAutoRedirect = false, UseCookies = false }) { Timeout = TimeSpan.FromSeconds(12) };
        using var request = new HttpRequestMessage(HttpMethod.Head, Releases + "/latest");
        using var response = await client.SendAsync(request, HttpCompletionOption.ResponseHeadersRead);
        return Parse(response.StatusCode, response.Headers.Location);
    }
}
