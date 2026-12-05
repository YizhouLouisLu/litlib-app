using System.Diagnostics;
using System.Net.Http.Json;
using System.Text.Json;
using Microsoft.Web.WebView2.Core;
using Microsoft.Web.WebView2.WinForms;

namespace LitLib;

internal static class Program
{
    [STAThread]
    private static int Main(string[] args)
    {
        ApplicationConfiguration.Initialize();
        var smoke = args.Length == 2 && args[0] == "--smoke";
        var home = smoke ? Path.GetFullPath(args[1]) : Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "LitLib");
        Directory.CreateDirectory(home);
        FileStream instance;
        try { instance = File.Open(Path.Combine(home, "instance.lock"), FileMode.OpenOrCreate, FileAccess.ReadWrite, FileShare.None); }
        catch (IOException)
        {
            if (!smoke) MessageBox.Show("文献库已经打开，或无法锁定数据目录。", "文献库");
            return 2;
        }
        using (instance)
        using (var window = new MainWindow(home, smoke))
        {
            Application.Run(window);
            return window.ExitStatus;
        }
    }
}

internal sealed class MainWindow : Form
{
    private readonly string home;
    private readonly bool smoke;
    private readonly LocalServer server;
    private readonly CancellationTokenSource shuttingDown = new();
    private readonly WebView2 view = new() { Dock = DockStyle.Fill, Visible = false };
    private readonly Label status = new() { Dock = DockStyle.Fill, TextAlign = ContentAlignment.MiddleCenter, Text = "正在启动文献库…" };
    private readonly System.Windows.Forms.Timer timer = new() { Interval = 1800000 };
    private readonly HttpClient local = new(new HttpClientHandler { UseProxy = false, AllowAutoRedirect = false }) { Timeout = TimeSpan.FromSeconds(10) };
    private CoreWebView2Environment? environment;
    private readonly ToolStripMenuItem autoCheck = new("自动检查更新") { CheckOnClick = true, Checked = true };
    private string settingsPath => Path.Combine(home, "windows-settings.json");
    private Settings settings;
    private bool checking;
    public int ExitStatus { get; private set; }
    private sealed record Settings(bool Automatic = true, DateTimeOffset? LastCheck = null, string? LastNotice = null);

    public MainWindow(string home, bool smoke)
    {
        this.home = home;
        this.smoke = smoke;
        settings = ReadSettings();
        server = new LocalServer(home, smoke ? 0 : 8787);
        Text = "文献库";
        ClientSize = new Size(1200, 800);
        MinimumSize = new Size(460, 420);
        StartPosition = FormStartPosition.CenterScreen;
        var menu = new MenuStrip();
        var main = new ToolStripMenuItem("文献库");
        main.DropDownItems.Add("设置 PDF 文件夹…", null, async (_, _) => await WithErrors(ChoosePdfFolder));
        main.DropDownItems.Add("从 JSON 备份导入…", null, async (_, _) => await WithErrors(ImportBackup));
        main.DropDownItems.Add("打开数据目录", null, (_, _) => ShellOpen(home));
        main.DropDownItems.Add(new ToolStripSeparator());
        main.DropDownItems.Add("检查更新…", null, async (_, _) => await CheckUpdates(true));
        autoCheck.Checked = settings.Automatic;
        autoCheck.CheckedChanged += (_, _) => { settings = settings with { Automatic = autoCheck.Checked }; SaveSettings(); };
        main.DropDownItems.Add(autoCheck);
        main.DropDownItems.Add(new ToolStripSeparator());
        main.DropDownItems.Add("退出", null, (_, _) => Close());
        var navigation = new ToolStripMenuItem("导航");
        navigation.DropDownItems.Add("科研项目台", null, (_, _) => Navigate(""));
        navigation.DropDownItems.Add("文献库", null, (_, _) => Navigate("library"));
        navigation.DropDownItems.Add("刷新", null, (_, _) => view.CoreWebView2?.Reload());
        menu.Items.AddRange(new ToolStripItem[] { main, navigation });
        MainMenuStrip = menu;
        Controls.Add(view);
        Controls.Add(status);
        Controls.Add(menu);
        timer.Tick += async (_, _) => await CheckUpdates(false);
        Shown += async (_, _) => await Start();
    }

    private async Task Start()
    {
        try
        {
            if (smoke)
            {
                // The CI fixture is created only in a caller-supplied temporary profile.
                var import = Path.Combine(home, "fixture.json");
                if (!File.Exists(import)) throw new FileNotFoundException("Smoke fixture missing", import);
                await ImportFile(import);
            }
            _ = CoreWebView2Environment.GetAvailableBrowserVersionString();
            environment = await CoreWebView2Environment.CreateAsync(userDataFolder: Path.Combine(home, "WebView2"));
            await server.StartAsync(shuttingDown.Token);
            await Initialize(view);
            if (IsDisposed || shuttingDown.IsCancellationRequested) return;
            status.Visible = false;
            view.Visible = true;
            if (smoke)
            {
                await RunSmoke();
                Close();
                return;
            }
            Navigate("");
            timer.Start();
            await CheckUpdates(false);
        }
        catch (Exception error) when (!shuttingDown.IsCancellationRequested)
        {
            ExitStatus = 1;
            if (smoke)
            {
                File.WriteAllText(Path.Combine(home, "smoke-result.txt"), error.ToString());
                Close();
            }
            else
            {
                var hint = error is WebView2RuntimeNotFoundException
                    ? "此电脑缺少 Microsoft Edge WebView2 Runtime。请从 Microsoft 安装 Evergreen Runtime 后再打开。"
                    : $"{error.Message}\n日志：{server.LogPath}";
                status.Text = hint;
            }
        }
        catch (Exception) when (shuttingDown.IsCancellationRequested) { }
    }

    private void Navigate(string route)
    {
        if (server.BaseUrl is Uri root && view.CoreWebView2 is not null) view.Source = new Uri(root, route);
    }

    private bool IsLocal(Uri uri) => server.BaseUrl is Uri root && uri.Scheme == root.Scheme && uri.Host == root.Host && uri.Port == root.Port && uri.UserInfo.Length == 0;

    private async Task Initialize(WebView2 web)
    {
        await web.EnsureCoreWebView2Async(environment);
        web.CoreWebView2.Settings.AreHostObjectsAllowed = false;
        if (web == view && server.BaseUrl is Uri root)
            await web.CoreWebView2.AddScriptToExecuteOnDocumentCreatedAsync(
                "if(window.top===window&&location.origin===" + JsonSerializer.Serialize(root.GetLeftPart(UriPartial.Authority)) +
                ")window.LITLIB_AI_SECRET=" + JsonSerializer.Serialize(server.UiSecret) + ";");
        web.CoreWebView2.NavigationStarting += (_, e) =>
        {
            if (Uri.TryCreate(e.Uri, UriKind.Absolute, out var uri) && IsLocal(uri)) return;
            e.Cancel = true;
            if (e.IsUserInitiated && Uri.TryCreate(e.Uri, UriKind.Absolute, out uri) && uri.Scheme is "http" or "https")
                ShellOpen(uri.AbsoluteUri);
        };
        web.CoreWebView2.NewWindowRequested += async (_, e) =>
        {
            e.Handled = true;
            if (!e.IsUserInitiated || !Uri.TryCreate(e.Uri, UriKind.Absolute, out var uri)) return;
            if (IsLocal(uri))
            {
                if (uri.AbsolutePath.StartsWith("/pdf/", StringComparison.Ordinal) || uri.AbsolutePath.StartsWith("/reader/", StringComparison.Ordinal))
                    await WithErrors(async () => { await OpenPdf(uri, test: false); });
                else view.Source = uri;
            }
            else if (uri.Scheme is "http" or "https") ShellOpen(uri.AbsoluteUri);
        };
        web.CoreWebView2.DownloadStarting += (_, e) =>
        {
            if (!Uri.TryCreate(e.DownloadOperation.Uri, UriKind.Absolute, out var uri) || !IsLocal(uri)) e.Cancel = true;
        };
    }

    private async Task<Form> OpenPdf(Uri uri, bool test)
    {
        var win = new Form { Text = "文献库 · PDF", ClientSize = new Size(900, 700), StartPosition = FormStartPosition.CenterParent };
        var pdf = new WebView2 { Dock = DockStyle.Fill };
        win.Controls.Add(pdf);
        win.Show(this);
        try
        {
            await Initialize(pdf);
            if (test) await Loaded(pdf, uri);
            else pdf.Source = uri;
            return win;
        }
        catch { win.Close(); throw; }
    }

    private static async Task Loaded(WebView2 web, Uri uri)
    {
        var waited = new TaskCompletionSource(TaskCreationOptions.RunContinuationsAsynchronously);
        void Complete(object? _, CoreWebView2NavigationCompletedEventArgs e)
        {
            if (e.IsSuccess) waited.TrySetResult();
            else waited.TrySetException(new InvalidOperationException($"Navigation failed: {e.WebErrorStatus} ({uri})"));
        }
        web.NavigationCompleted += Complete;
        try { web.Source = uri; await waited.Task.WaitAsync(TimeSpan.FromSeconds(20)); }
        finally { web.NavigationCompleted -= Complete; }
    }

    private async Task RunSmoke()
    {
        var root = server.BaseUrl!;
        await Loaded(view, root);
        var board = JsonSerializer.Deserialize<string>(await view.ExecuteScriptAsync("document.title"));
        if (board?.Contains("科研项目台") != true) throw new InvalidDataException("board not loaded in WebView2");
        await Loaded(view, new Uri(root, "library"));
        var library = JsonSerializer.Deserialize<string>(await view.ExecuteScriptAsync("document.title"));
        if (library?.Contains("文献库") != true) throw new InvalidDataException("library not loaded in WebView2");
        using (var noSecret = new HttpRequestMessage(HttpMethod.Get, new Uri(root, "api/ai/settings")))
        {
            noSecret.Headers.Add("X-Litlib", "1");
            using var response = await local.SendAsync(noSecret);
            if (response.StatusCode != System.Net.HttpStatusCode.Forbidden) throw new InvalidDataException("AI settings leaked outside the app");
        }
        var ai = JsonSerializer.Deserialize<string>(await view.ExecuteScriptAsync("typeof window.LITLIB_AI_SECRET"));
        if (ai != "string") throw new InvalidDataException("WebView2 did not receive its AI credential");
        using (var appOnly = new HttpRequestMessage(HttpMethod.Get, new Uri(root, "api/ai/settings")))
        {
            appOnly.Headers.Add("X-Litlib", "1");
            appOnly.Headers.Add("X-Litlib-AI", server.UiSecret);
            using var response = await local.SendAsync(appOnly);
            response.EnsureSuccessStatusCode();
        }
        using (var feed = await local.GetAsync(new Uri(root, "static/feed.js"))) feed.EnsureSuccessStatusCode();
        var data = await local.GetStringAsync(new Uri(root, "api/all"));
        if (!data.Contains("Portable UI fixture")) throw new InvalidDataException("import not visible");
        var pdfUri = new Uri(root, "pdf/" + Uri.EscapeDataString("示例.pdf"));
        using (var pdf = await local.GetAsync(pdfUri))
            if (pdf.Content.Headers.ContentType?.MediaType != "application/pdf" || !pdf.IsSuccessStatusCode) throw new InvalidDataException("bad PDF response");
        using (var pdfWindow = await OpenPdf(pdfUri, test: true)) pdfWindow.Close();
        var stable = await Updates.Latest();
        if (stable is null) throw new InvalidDataException("release lookup failed");
        File.WriteAllText(Path.Combine(home, "smoke-result.txt"), $"PASS: WebView2 pages, feed and protected AI settings, restored record, PDF window and GitHub {stable.Value.Version}; backend PID {server.ProcessId}");
    }

    private async Task ImportFile(string file)
    {
        var start = LocalServer.Backend(home);
        start.ArgumentList.Add("--import");
        start.ArgumentList.Add(file);
        using var process = Process.Start(start) ?? throw new InvalidOperationException("无法启动导入程序。");
        await process.WaitForExitAsync(shuttingDown.Token).WaitAsync(TimeSpan.FromSeconds(45));
        if (process.ExitCode != 0) throw new InvalidOperationException("导入失败，请确认选择的是文献库导出的 JSON 文件。");
    }

    private async Task ImportBackup()
    {
        if (server.BaseUrl is null) return;
        using var picker = new OpenFileDialog { Filter = "文献库 JSON 备份 (*.json)|*.json", Title = "选择文献库备份" };
        if (picker.ShowDialog(this) != DialogResult.OK) return;
        if (MessageBox.Show(this, "导入将合并备份，可能覆盖同 ID 的条目。建议先导出当前库。继续？", "合并备份", MessageBoxButtons.OKCancel) != DialogResult.OK) return;
        await ImportFile(picker.FileName);
        view.CoreWebView2.Reload();
        MessageBox.Show(this, "备份已导入。PDF 文件需单独复制或重新指定文件夹。", "文献库");
    }

    private async Task ChoosePdfFolder()
    {
        if (server.BaseUrl is not Uri root) return;
        using var picker = new FolderBrowserDialog { Description = "选择论文 PDF 文件夹", UseDescriptionForTitle = true };
        if (picker.ShowDialog(this) != DialogResult.OK) return;
        using var request = new HttpRequestMessage(HttpMethod.Post, new Uri(root, "api/settings/pdf"));
        request.Headers.Add("X-Litlib", "1");
        request.Content = JsonContent.Create(new { path = picker.SelectedPath });
        using var result = await local.SendAsync(request, shuttingDown.Token);
        if (!result.IsSuccessStatusCode) throw new InvalidOperationException("未能设置 PDF 文件夹。");
        view.CoreWebView2.Reload();
    }

    private Settings ReadSettings()
    {
        try { return JsonSerializer.Deserialize<Settings>(File.ReadAllText(settingsPath)) ?? new(); }
        catch (IOException) { return new(); }
        catch (JsonException) { return new(); }
    }

    private void SaveSettings()
    {
        try { File.WriteAllText(settingsPath, JsonSerializer.Serialize(settings)); }
        catch (IOException) { }
        catch (UnauthorizedAccessException) { }
    }

    private async Task CheckUpdates(bool manual)
    {
        if (checking) return;
        var now = DateTimeOffset.UtcNow;
        if (!manual && (!settings.Automatic || (settings.LastCheck is { } last && last <= now && now - last < TimeSpan.FromHours(24)))) return;
        checking = true;
        settings = settings with { LastCheck = now };
        SaveSettings();
        try
        {
            var release = await Updates.Latest();
            if (IsDisposed || shuttingDown.IsCancellationRequested) return;
            if (release is { } available && available.Version > Updates.Installed)
            {
                if (!manual && (!settings.Automatic || settings.LastNotice == available.Page.AbsoluteUri)) return;
                settings = settings with { LastNotice = available.Page.AbsoluteUri };
                SaveSettings();
                if (MessageBox.Show(this, $"发现新版 {available.Version.ToString(3)}。打开 GitHub 下载页？应用不会自动安装。", "文献库更新", MessageBoxButtons.YesNo) == DialogResult.Yes)
                    ShellOpen(available.Page.AbsoluteUri);
            }
            else if (manual) MessageBox.Show(this, release is null ? "没有可用的正式版。" : "已是最新版。", "文献库更新");
        }
        catch (Exception) { if (manual && !IsDisposed) MessageBox.Show(this, "无法检查更新，请检查网络后重试。", "文献库更新"); }
        finally { checking = false; }
    }

    private async Task WithErrors(Func<Task> action)
    {
        try { await action(); }
        catch (Exception e) { if (!IsDisposed && !shuttingDown.IsCancellationRequested) MessageBox.Show(this, e.Message, "文献库"); }
    }

    private void ShellOpen(string path)
    {
        try { Process.Start(new ProcessStartInfo(path) { UseShellExecute = true }); }
        catch (Exception e) { if (!IsDisposed) MessageBox.Show(this, e.Message, "文献库"); }
    }

    protected override void OnFormClosed(FormClosedEventArgs e)
    {
        timer.Stop();
        shuttingDown.Cancel();
        server.Dispose();
        base.OnFormClosed(e);
    }
}
