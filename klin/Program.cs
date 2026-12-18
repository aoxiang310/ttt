using System.Text;
using System.Text.Json;
var builder = WebApplication.CreateBuilder(args);
builder.WebHost.UseUrls("http://localhost:5180");
var app = builder.Build();

app.UseDefaultFiles();
app.UseStaticFiles(new StaticFileOptions
{
    // 页面改动后浏览器常常仍用旧缓存，这里对 HTML 强制不缓存
    OnPrepareResponse = ctx =>
    {
        if (ctx.File.Name.EndsWith(".html", StringComparison.OrdinalIgnoreCase))
        {
            ctx.Context.Response.Headers["Cache-Control"] = "no-cache, no-store, must-revalidate";
            ctx.Context.Response.Headers["Pragma"] = "no-cache";
            ctx.Context.Response.Headers["Expires"] = "0";
        }
    }
});

app.MapGet("/index_daily", async (string ts_code, string start_date, string end_date) =>
{
    using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(15) };
    var url = $"http://localhost:5000/index_daily?ts_code={ts_code}&start_date={start_date}&end_date={end_date}";
    try
    {
        var resp = await http.GetStringAsync(url);
        return Results.Text(resp, "application/json", System.Text.Encoding.UTF8);
    }
    catch (TaskCanceledException)
    {
        return Results.Json(new { error = "数据源(localhost:5000)超时，请确认API服务已启动" });
    }
    catch (Exception ex)
    {
        return Results.Json(new { error = ex.Message });
    }
});

// 特征数据导出 - 滑动窗口300条保存CSV到DATA文件夹
app.MapPost("/export_features", async (HttpContext ctx) =>
{
    using var reader = new StreamReader(ctx.Request.Body);
    var body = await reader.ReadToEndAsync();
    using var doc = JsonDocument.Parse(body);
    var root = doc.RootElement;

    var code = root.GetProperty("code").GetString()!;
    var dates = root.GetProperty("dates").EnumerateArray().Select(x => x.GetString()!).ToArray();
    var ohlc = root.GetProperty("ohlc").EnumerateArray().Select(x => x.EnumerateArray().Select(v => v.GetDouble()).ToArray()).ToArray();
    var ma5 = root.GetProperty("ma5").EnumerateArray().Select(x => { var s = x.GetString() ?? ""; return s == "-" ? "-" : s; }).ToArray();
    var ma10 = root.GetProperty("ma10").EnumerateArray().Select(x => { var s = x.GetString() ?? ""; return s == "-" ? "-" : s; }).ToArray();
    var ma26 = root.GetProperty("ma26").EnumerateArray().Select(x => { var s = x.GetString() ?? ""; return s == "-" ? "-" : s; }).ToArray();

    // 特征字典: date -> featureName / needConfirm / result
    var featureMap = new Dictionary<string, string>();
    var confirmMap = new Dictionary<string, bool>();
    var resultMap = new Dictionary<string, string>();
    var feature2Map = new Dictionary<string, string>();
    if (root.TryGetProperty("features", out var featsEl))
    {
        foreach (var f in featsEl.EnumerateArray())
        {
            var date = f.GetProperty("date").GetString()!;
            var name = f.GetProperty("features").GetString()!;
            featureMap[date] = name;
            if (f.TryGetProperty("needConfirm", out var ncEl)) confirmMap[date] = ncEl.GetBoolean();
            if (f.TryGetProperty("feature2", out var f2El))
            {
                var f2 = f2El.GetString() ?? "";
                if (!string.IsNullOrEmpty(f2)) feature2Map[date] = f2;
            }
            if (f.TryGetProperty("result", out var resEl))
            {
                var rs = resEl.GetString() ?? "";
                if (!string.IsNullOrEmpty(rs)) resultMap[date] = rs;
            }
        }
    }

    // 找到第一个MA26有值的索引
    int firstValid = 0;
    for (int i = 0; i < ma26.Length; i++)
    {
        if (ma26[i] != "-") { firstValid = i; break; }
    }

    int batchSize = 300;
    int total = dates.Length;
    int count = 0;

    // 确保DATA文件夹存在
    var dataDir = Path.Combine(AppContext.BaseDirectory, "DATA");
    // 如果运行目录下没有DATA，用项目目录
    if (!Directory.Exists(dataDir)) dataDir = Path.Combine(Directory.GetCurrentDirectory(), "DATA");
    // 优先用项目根目录
    var projDir = AppContext.BaseDirectory;
    while (!Directory.Exists(Path.Combine(projDir, "Program.cs")) && !File.Exists(Path.Combine(projDir, "Program.cs")))
    {
        var parent = Directory.GetParent(projDir);
        if (parent == null) break;
        projDir = parent.FullName;
    }
    dataDir = Path.Combine(projDir, "DATA");
    Directory.CreateDirectory(dataDir);

    // 滑动窗口导出
    for (int start = firstValid; start + batchSize <= total; start++)
    {
        var sb = new StringBuilder();
        sb.AppendLine("\uFEFF时间,显示序号,开盘价,收盘价,最高价,最低价,MA5,MA10,MA26,特征2");

        // 最后一条K线的特征
        var lastIndex = start + batchSize - 1;
        var lastDateStr = dates[lastIndex].Replace("-", "");
        var lastFeat = featureMap.TryGetValue(dates[lastIndex], out var lf1) ? lf1
                     : featureMap.TryGetValue(lastDateStr, out var lf2) ? lf2 : "";

        // 1) 计算该滑动窗口内所有价格的 min / max（含 OHLC 开收高低 + 非空 MA5/MA10/MA26）
        double minVal = double.MaxValue, maxVal = double.MinValue;
        for (int i = start; i < start + batchSize; i++)
        {
            void Acc(double v) { if (v < minVal) minVal = v; if (v > maxVal) maxVal = v; }
            for (int k = 0; k < 4; k++) Acc(ohlc[i][k]);                         // [0]开 [1]收 [2]低 [3]高
            if (ma5[i]  != "-" && double.TryParse(ma5[i],  out var m5))  Acc(m5);
            if (ma10[i] != "-" && double.TryParse(ma10[i], out var m10)) Acc(m10);
            if (ma26[i] != "-" && double.TryParse(ma26[i], out var m26)) Acc(m26);
        }
        double range = maxVal - minVal;
        if (range <= 0) range = 1e-9; // 避免除0
        string Norm(double v) => ((v - minVal) / range).ToString("F6");
        string NormMA(string s) => (s != "-" && double.TryParse(s, out var v)) ? Norm(v) : "-";

        // 2) 逐行写入（7列价格均按窗口范围归一化；特征2列：窗口最后一条有标注写1，其余写0）
        for (int i = start; i < start + batchSize; i++)
        {
            var dateStr = dates[i].Replace("-", "");
            var feat = featureMap.TryGetValue(dates[i], out var f1) ? f1
                     : featureMap.TryGetValue(dateStr, out var f2) ? f2 : "";
            var displayNum = i - start + 1;
            var f2Raw = feature2Map.TryGetValue(dates[i], out var f2a) ? f2a
                     : (feature2Map.TryGetValue(dateStr, out var f2b) ? f2b : "");
            // 仅窗口最后一行(i==lastIndex)有特征2值时写1，其余全部写0
            string feature2Label = (i == lastIndex && !string.IsNullOrEmpty(f2Raw)) ? "1" : "0";
            var resultCell = resultMap.TryGetValue(dates[i], out var r1) ? r1
                           : (resultMap.TryGetValue(dateStr, out var r2) ? r2 : "");
            var confirmCell = (confirmMap.TryGetValue(dates[i], out var c1) ? c1
                           : (confirmMap.TryGetValue(dateStr, out var c2) ? c2 : false)) ? "是" : "否";
            sb.AppendLine(string.Join(",",
                dates[i],
                displayNum,
                Norm(ohlc[i][0]),
                Norm(ohlc[i][1]),
                Norm(ohlc[i][3]),
                Norm(ohlc[i][2]),
                NormMA(ma5[i]),
                NormMA(ma10[i]),
                NormMA(ma26[i]),
                feature2Label
            ));
        }

        // 取最后一条K线的特征2作为文件夹名，无特征2则放入"无特征"文件夹
        var lastFeature2 = feature2Map.TryGetValue(dates[lastIndex], out var f2_1) ? f2_1
                         : (feature2Map.TryGetValue(lastDateStr, out var f2_2) ? f2_2 : "");
        string folderName;
        if (!string.IsNullOrEmpty(lastFeature2))
            folderName = lastFeature2;
        else
            folderName = "无特征";

        // 文件名部分：若最后一条有特征2，用特征2；否则用序号（不再依赖已移除的特征名称和结果）
        string namePart;
        if (!string.IsNullOrEmpty(lastFeature2))
            namePart = lastFeature2;
        else
            namePart = (start - firstValid + 1).ToString();
        // 清理文件名和文件夹名中的非法字符
        foreach (var ch in Path.GetInvalidFileNameChars()) { namePart = namePart.Replace(ch, '_'); folderName = folderName.Replace(ch, '_'); }
        foreach (var ch in Path.GetInvalidPathChars()) { folderName = folderName.Replace(ch, '_'); }

        var baseName = $"{code}_{namePart}_{dates[start].Replace("-","")}_{dates[lastIndex].Replace("-","")}.csv";
        var subDir = Path.Combine(dataDir, folderName);
        Directory.CreateDirectory(subDir);
        // 严格不删除之前保存的：若同名已存在则追加序号(_2/_3/...)，直到找到可用文件名
        var filePath = Path.Combine(subDir, baseName);
        if (File.Exists(filePath))
        {
            int dupN = 2;
            string tryPath;
            do
            {
                tryPath = Path.Combine(subDir, $"{Path.GetFileNameWithoutExtension(baseName)}_{dupN}.csv");
                dupN++;
            } while (File.Exists(tryPath));
            filePath = tryPath;
        }
        await File.WriteAllTextAsync(filePath, sb.ToString(), Encoding.UTF8);
        count++;
    }

    return Results.Json(new { success = true, count = count, dir = dataDir });
});

// 单条特征保留 - 以指定K线为窗口最后一条，导出一个CSV到DATA/临时/文件夹
app.MapPost("/export_single", async (HttpContext ctx) =>
{
    using var reader = new StreamReader(ctx.Request.Body);
    var body = await reader.ReadToEndAsync();
    using var doc = JsonDocument.Parse(body);
    var root = doc.RootElement;

    var code = root.GetProperty("code").GetString()!;
    var dates = root.GetProperty("dates").EnumerateArray().Select(x => x.GetString()!).ToArray();
    var ohlc = root.GetProperty("ohlc").EnumerateArray().Select(x => x.EnumerateArray().Select(v => v.GetDouble()).ToArray()).ToArray();
    var ma5 = root.GetProperty("ma5").EnumerateArray().Select(x => { var s = x.GetString() ?? ""; return s == "-" ? "-" : s; }).ToArray();
    var ma10 = root.GetProperty("ma10").EnumerateArray().Select(x => { var s = x.GetString() ?? ""; return s == "-" ? "-" : s; }).ToArray();
    var ma26 = root.GetProperty("ma26").EnumerateArray().Select(x => { var s = x.GetString() ?? ""; return s == "-" ? "-" : s; }).ToArray();
    var targetDate = root.GetProperty("targetDate").GetString()!;

    // 特征2字典
    var feature2Map = new Dictionary<string, string>();
    if (root.TryGetProperty("features", out var featsEl))
    {
        foreach (var f in featsEl.EnumerateArray())
        {
            var date = f.GetProperty("date").GetString()!;
            if (f.TryGetProperty("feature2", out var f2El))
            {
                var f2 = f2El.GetString() ?? "";
                if (!string.IsNullOrEmpty(f2)) feature2Map[date] = f2;
            }
        }
    }

    // 找到targetDate的索引
    int targetIdx = -1;
    for (int i = 0; i < dates.Length; i++)
    {
        if (dates[i] == targetDate) { targetIdx = i; break; }
    }
    if (targetIdx < 0)
        return Results.Json(new { success = false, error = "找不到目标日期" });

    // 找到firstValid
    int firstValid = 0;
    for (int i = 0; i < ma26.Length; i++)
    {
        if (ma26[i] != "-") { firstValid = i; break; }
    }

    int batchSize = 300;
    int start = targetIdx - batchSize + 1;
    if (start < firstValid)
        return Results.Json(new { success = false, error = "当前K线往前不足300条有效数据" });

    int lastIndex = targetIdx;

    // 找到项目根目录
    var projDir = AppContext.BaseDirectory;
    while (!File.Exists(Path.Combine(projDir, "Program.cs")))
    {
        var parent = Directory.GetParent(projDir);
        if (parent == null) break;
        projDir = parent.FullName;
    }
    var dataDir = Path.Combine(projDir, "DATA", "临时");
    Directory.CreateDirectory(dataDir);

    // 计算窗口内min/max（含 OHLC + 非空MA5/MA10/MA26）
    double minVal = double.MaxValue, maxVal = double.MinValue;
    for (int i = start; i <= lastIndex; i++)
    {
        void Acc(double v) { if (v < minVal) minVal = v; if (v > maxVal) maxVal = v; }
        for (int k = 0; k < 4; k++) Acc(ohlc[i][k]);
        if (ma5[i]  != "-" && double.TryParse(ma5[i],  out var m5))  Acc(m5);
        if (ma10[i] != "-" && double.TryParse(ma10[i], out var m10)) Acc(m10);
        if (ma26[i] != "-" && double.TryParse(ma26[i], out var m26)) Acc(m26);
    }
    double range = maxVal - minVal;
    if (range <= 0) range = 1e-9;
    string Norm(double v) => ((v - minVal) / range).ToString("F6");
    string NormMA(string s) => (s != "-" && double.TryParse(s, out var v)) ? Norm(v) : "-";

    // 写CSV（10列：时间,显示序号,开,收,高,低,MA5,MA10,MA26,特征2）
    var sb = new StringBuilder();
    sb.AppendLine("\uFEFF时间,显示序号,开盘价,收盘价,最高价,最低价,MA5,MA10,MA26,特征2");
    for (int i = start; i <= lastIndex; i++)
    {
        var dateStr = dates[i].Replace("-", "");
        var f2Raw = feature2Map.TryGetValue(dates[i], out var f2a) ? f2a
                 : (feature2Map.TryGetValue(dateStr, out var f2b) ? f2b : "");
        // 仅窗口最后一条有特征2值时写1，其余写0
        string feature2Label = (i == lastIndex && !string.IsNullOrEmpty(f2Raw)) ? "1" : "0";
        var displayNum = i - start + 1;
        sb.AppendLine(string.Join(",",
            dates[i],
            displayNum,
            Norm(ohlc[i][0]),
            Norm(ohlc[i][1]),
            Norm(ohlc[i][3]),
            Norm(ohlc[i][2]),
            NormMA(ma5[i]),
            NormMA(ma10[i]),
            NormMA(ma26[i]),
            feature2Label
        ));
    }

    // 文件夹名和文件名：按窗口最后一条的feature2分类
    var lastFeature2 = feature2Map.TryGetValue(dates[lastIndex], out var f2_1) ? f2_1
                     : (feature2Map.TryGetValue(dates[lastIndex].Replace("-", ""), out var f2_2) ? f2_2 : "");
    string folderName;
    if (!string.IsNullOrEmpty(lastFeature2))
        folderName = lastFeature2;
    else
        folderName = "无特征";
    string namePart;
    if (!string.IsNullOrEmpty(lastFeature2))
        namePart = lastFeature2;
    else
        namePart = "1";
    foreach (var ch in Path.GetInvalidFileNameChars()) { namePart = namePart.Replace(ch, '_'); folderName = folderName.Replace(ch, '_'); }
    foreach (var ch in Path.GetInvalidPathChars()) { folderName = folderName.Replace(ch, '_'); }

    var subDir = Path.Combine(dataDir, folderName);
    Directory.CreateDirectory(subDir);

    var baseName = $"{code}_{namePart}_{dates[start].Replace("-","")}_{dates[lastIndex].Replace("-","")}.csv";
    var filePath = Path.Combine(subDir, baseName);
    // 同名追加序号
    if (File.Exists(filePath))
    {
        int dupN = 2;
        string tryPath;
        do
        {
            tryPath = Path.Combine(subDir, $"{Path.GetFileNameWithoutExtension(baseName)}_{dupN}.csv");
            dupN++;
        } while (File.Exists(tryPath));
        filePath = tryPath;
    }
    await File.WriteAllTextAsync(filePath, sb.ToString(), Encoding.UTF8);

    return Results.Json(new { success = true, file = Path.GetFileName(filePath), dir = subDir });
});

// 特征数据保存 - 当前K线往前300条(含K线/均线/波峰波谷)保存到DATA/特征名称/文件夹
app.MapPost("/export_feature_data", async (HttpContext ctx) =>
{
    using var reader = new StreamReader(ctx.Request.Body);
    var body = await reader.ReadToEndAsync();
    using var doc = JsonDocument.Parse(body);
    var root = doc.RootElement;

    var code = root.GetProperty("code").GetString()!;
    var dates = root.GetProperty("dates").EnumerateArray().Select(x => x.GetString()!).ToArray();
    var ohlc = root.GetProperty("ohlc").EnumerateArray().Select(x => x.EnumerateArray().Select(v => v.GetDouble()).ToArray()).ToArray();
    var ma5 = root.GetProperty("ma5").EnumerateArray().Select(x => { var s = x.GetString() ?? ""; return s == "-" ? "-" : s; }).ToArray();
    var ma10 = root.GetProperty("ma10").EnumerateArray().Select(x => { var s = x.GetString() ?? ""; return s == "-" ? "-" : s; }).ToArray();
    var ma26 = root.GetProperty("ma26").EnumerateArray().Select(x => { var s = x.GetString() ?? ""; return s == "-" ? "-" : s; }).ToArray();
    var targetDate = root.GetProperty("targetDate").GetString()!;

    // 特征3/特征2字典
    var feature3Map = new Dictionary<string, string>();
    var feature2Map = new Dictionary<string, string>();
    if (root.TryGetProperty("features", out var featsEl))
    {
        foreach (var f in featsEl.EnumerateArray())
        {
            var date = f.GetProperty("date").GetString()!;
            if (f.TryGetProperty("feature3", out var f3El))
            {
                var f3 = f3El.GetString() ?? "";
                if (!string.IsNullOrEmpty(f3)) feature3Map[date] = f3;
            }
            if (f.TryGetProperty("feature2", out var f2El))
            {
                var f2 = f2El.GetString() ?? "";
                if (!string.IsNullOrEmpty(f2)) feature2Map[date] = f2;
            }
        }
    }

    // 波峰(1)/波谷(2)标记字典
    var waveMarks = new Dictionary<int, int>();
    if (root.TryGetProperty("waves", out var wavesEl))
    {
        if (wavesEl.TryGetProperty("peaks", out var peaksEl))
            foreach (var p in peaksEl.EnumerateArray())
                waveMarks[p.GetProperty("barIndex").GetInt32()] = 1;
        if (wavesEl.TryGetProperty("valleys", out var valleysEl))
            foreach (var v in valleysEl.EnumerateArray())
                waveMarks[v.GetProperty("barIndex").GetInt32()] = 2;
    }

    // 找到targetDate的索引
    int targetIdx = -1;
    for (int i = 0; i < dates.Length; i++)
    {
        if (dates[i] == targetDate) { targetIdx = i; break; }
    }
    if (targetIdx < 0)
        return Results.Json(new { success = false, error = "找不到目标日期" });

    // 找到firstValid
    int firstValid = 0;
    for (int i = 0; i < ma26.Length; i++)
    {
        if (ma26[i] != "-") { firstValid = i; break; }
    }

    int batchSize = 300;
    int start = targetIdx - batchSize + 1;
    if (start < firstValid)
        return Results.Json(new { success = false, error = "当前K线往前不足300条有效数据" });

    int lastIndex = targetIdx;

    // 找到项目根目录
    var projDir = AppContext.BaseDirectory;
    while (!File.Exists(Path.Combine(projDir, "Program.cs")))
    {
        var parent = Directory.GetParent(projDir);
        if (parent == null) break;
        projDir = parent.FullName;
    }
    var dataDir = Path.Combine(projDir, "DATA");
    Directory.CreateDirectory(dataDir);

    // 计算窗口内min/max（含 OHLC + 非空MA5/MA10/MA26）
    double minVal = double.MaxValue, maxVal = double.MinValue;
    for (int i = start; i <= lastIndex; i++)
    {
        void Acc(double v) { if (v < minVal) minVal = v; if (v > maxVal) maxVal = v; }
        for (int k = 0; k < 4; k++) Acc(ohlc[i][k]);
        if (ma5[i]  != "-" && double.TryParse(ma5[i],  out var m5))  Acc(m5);
        if (ma10[i] != "-" && double.TryParse(ma10[i], out var m10)) Acc(m10);
        if (ma26[i] != "-" && double.TryParse(ma26[i], out var m26)) Acc(m26);
    }
    double range = maxVal - minVal;
    if (range <= 0) range = 1e-9;
    string Norm(double v) => ((v - minVal) / range).ToString("F6");
    string NormMA(string s) => (s != "-" && double.TryParse(s, out var v)) ? Norm(v) : "-";

    // 写CSV（10列：时间,显示序号,开,收,高,低,MA5,MA10,MA26,波峰波谷[1峰2谷0无]）
    var sb = new StringBuilder();
    sb.AppendLine("\uFEFF时间,显示序号,开盘价,收盘价,最高价,最低价,MA5,MA10,MA26,波峰波谷");
    for (int i = start; i <= lastIndex; i++)
    {
        var waveMark = waveMarks.TryGetValue(i, out var wm) ? wm.ToString() : "0";
        var displayNum = i - start + 1;
        sb.AppendLine(string.Join(",",
            dates[i],
            displayNum,
            Norm(ohlc[i][0]),
            Norm(ohlc[i][1]),
            Norm(ohlc[i][3]),
            Norm(ohlc[i][2]),
            NormMA(ma5[i]),
            NormMA(ma10[i]),
            NormMA(ma26[i]),
            waveMark
        ));
    }

    // 文件夹名：窗口最后一条的特征3优先，其次特征2，都无则"无特征"
    string GetFeat(Dictionary<string, string> map, string date) =>
        map.TryGetValue(date, out var v1) ? v1
        : (map.TryGetValue(date.Replace("-", ""), out var v2) ? v2 : "");
    var lastF3 = GetFeat(feature3Map, dates[lastIndex]);
    var lastF2 = GetFeat(feature2Map, dates[lastIndex]);
    string featName = !string.IsNullOrEmpty(lastF3) ? lastF3 : (!string.IsNullOrEmpty(lastF2) ? lastF2 : "无特征");
    string folderName = featName;
    string namePart = featName;
    foreach (var ch in Path.GetInvalidFileNameChars()) { namePart = namePart.Replace(ch, '_'); folderName = folderName.Replace(ch, '_'); }
    foreach (var ch in Path.GetInvalidPathChars()) { folderName = folderName.Replace(ch, '_'); }

    var subDir = Path.Combine(dataDir, folderName);
    Directory.CreateDirectory(subDir);

    var baseName = $"{code}_{namePart}_{dates[start].Replace("-","")}_{dates[lastIndex].Replace("-","")}.csv";
    var filePath = Path.Combine(subDir, baseName);
    // 同名追加序号
    if (File.Exists(filePath))
    {
        int dupN = 2;
        string tryPath;
        do
        {
            tryPath = Path.Combine(subDir, $"{Path.GetFileNameWithoutExtension(baseName)}_{dupN}.csv");
            dupN++;
        } while (File.Exists(tryPath));
        filePath = tryPath;
    }
    await File.WriteAllTextAsync(filePath, sb.ToString(), Encoding.UTF8);

    return Results.Json(new { success = true, file = Path.GetFileName(filePath), dir = subDir });
});

// ====== 特征数据浏览：列出DATA文件夹 / 文件 / 读取CSV ======
static string GetProjDir()
{
    var projDir = AppContext.BaseDirectory;
    while (!File.Exists(Path.Combine(projDir, "Program.cs")))
    {
        var parent = Directory.GetParent(projDir);
        if (parent == null) break;
        projDir = parent.FullName;
    }
    return projDir;
}

// 列出DATA下的文件夹
app.MapGet("/data_dirs", () =>
{
    var dataDir = Path.Combine(GetProjDir(), "DATA");
    if (!Directory.Exists(dataDir)) return Results.Json(new { dirs = Array.Empty<string>() });
    var dirs = Directory.GetDirectories(dataDir).Select(d => Path.GetFileName(d)).OrderBy(d => d).ToArray();
    return Results.Json(new { dirs });
});

// 列出指定文件夹内的CSV文件
app.MapGet("/data_files", (string dir) =>
{
    if (string.IsNullOrEmpty(dir) || dir.Contains("..") || dir.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
        return Results.Json(new { files = Array.Empty<string>() });
    var subDir = Path.Combine(GetProjDir(), "DATA", dir);
    if (!Directory.Exists(subDir)) return Results.Json(new { files = Array.Empty<string>() });
    var files = Directory.GetFiles(subDir, "*.csv").Select(f => Path.GetFileName(f)).OrderBy(f => f).ToArray();
    return Results.Json(new { files });
});

// 读取指定CSV文件内容（表头+行）
app.MapGet("/data_file", (string dir, string file) =>
{
    if (string.IsNullOrEmpty(dir) || dir.Contains("..") || dir.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0
        || string.IsNullOrEmpty(file) || file.Contains("..") || file.IndexOfAny(Path.GetInvalidFileNameChars()) >= 0)
        return Results.Json(new { error = "非法路径" });
    var path = Path.Combine(GetProjDir(), "DATA", dir, file);
    if (!File.Exists(path)) return Results.Json(new { error = "文件不存在" });
    var content = File.ReadAllText(path, Encoding.UTF8);
    var lines = content.Split('\n', StringSplitOptions.RemoveEmptyEntries);
    if (lines.Length < 2) return Results.Json(new { error = "文件无数据" });
    var header = lines[0].Trim().TrimStart('\uFEFF').TrimEnd('\r').Split(',');
    var rows = lines.Skip(1).Select(l => l.TrimEnd('\r').Split(',')).ToArray();
    return Results.Json(new { header, rows });
});

// 保存生成的K线数据到 DATA/生成数据/ 文件夹
app.MapPost("/save_generated", async (HttpContext ctx) =>
{
    using var reader = new StreamReader(ctx.Request.Body);
    var body = await reader.ReadToEndAsync();
    using var doc = JsonDocument.Parse(body);
    var root = doc.RootElement;

    var sourceFile = root.GetProperty("sourceFile").GetString() ?? "data";
    // 去掉扩展名作为基础名的一部分
    var baseName = Path.GetFileNameWithoutExtension(sourceFile);
    foreach (var ch in Path.GetInvalidFileNameChars()) baseName = baseName.Replace(ch, '_');

    var dataDir = Path.Combine(GetProjDir(), "DATA", "生成数据");
    Directory.CreateDirectory(dataDir);

    // 波峰波谷标记字典
    var saved = 0;
    foreach (var item in root.GetProperty("items").EnumerateArray())
    {
        var name = item.GetProperty("name").GetString() ?? "gen";
        foreach (var ch in Path.GetInvalidFileNameChars()) name = name.Replace(ch, '_');
        var dates = item.GetProperty("dates").EnumerateArray().Select(x => x.GetString()!).ToArray();
        var ohlc = item.GetProperty("ohlc").EnumerateArray().Select(x => x.EnumerateArray().Select(v => v.GetDouble()).ToArray()).ToArray();
        var ma5 = item.GetProperty("ma5").EnumerateArray().Select(x => x.ToString()).ToArray();
        var ma10 = item.GetProperty("ma10").EnumerateArray().Select(x => x.ToString()).ToArray();
        var ma26 = item.GetProperty("ma26").EnumerateArray().Select(x => x.ToString()).ToArray();
        var waves = item.GetProperty("waves").EnumerateArray().Select(x => x.GetInt32()).ToArray();

        var sb = new StringBuilder();
        sb.AppendLine("\uFEFF时间,显示序号,开盘价,收盘价,最高价,最低价,MA5,MA10,MA26,波峰波谷");
        for (int i = 0; i < dates.Length; i++)
        {
            var m5 = (string.IsNullOrEmpty(ma5[i]) || ma5[i] == "null" || ma5[i] == "-") ? "-" : ma5[i];
            var m10v = (string.IsNullOrEmpty(ma10[i]) || ma10[i] == "null" || ma10[i] == "-") ? "-" : ma10[i];
            var m26 = (string.IsNullOrEmpty(ma26[i]) || ma26[i] == "null" || ma26[i] == "-") ? "-" : ma26[i];
            sb.AppendLine(string.Join(",",
                dates[i],
                i + 1,
                ohlc[i][0].ToString("F6"),
                ohlc[i][1].ToString("F6"),
                ohlc[i][3].ToString("F6"),
                ohlc[i][2].ToString("F6"),
                m5, m10v, m26,
                i < waves.Length ? waves[i] : 0
            ));
        }
        var stamp = DateTime.Now.ToString("yyyyMMdd_HHmmss");
        var filePath = Path.Combine(dataDir, $"{baseName}_{name}_{stamp}.csv");
        // 同秒重名追加序号
        var dupN = 2;
        while (File.Exists(filePath))
        {
            filePath = Path.Combine(dataDir, $"{baseName}_{name}_{stamp}_{dupN}.csv");
            dupN++;
        }
        await File.WriteAllTextAsync(filePath, sb.ToString(), Encoding.UTF8);
        saved++;
    }
    return Results.Json(new { success = true, saved = saved });
});

// ====== 南华指数列表：优先从行情服务实时拉取，失败回退本地缓存 ======
var nhListCachePath = Path.Combine(GetProjDir(), "DATA", "南华指数列表.json");

static string StripIndexName(string name)
{
    var s = name.Trim();
    if (s.StartsWith("南华")) s = s[2..];
    if (s.EndsWith("指数")) s = s[..^2];
    return s;
}

async Task<List<Dictionary<string, string>>> FetchNhListFromUpstreamAsync()
{
    var list = new List<Dictionary<string, string>>();
    try
    {
        using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(30) };
        var resp = await http.GetStringAsync("http://localhost:5000/index_basic?market=NH");
        using var doc = JsonDocument.Parse(resp);
        if (doc.RootElement.ValueKind == JsonValueKind.Array)
        {
            foreach (var el in doc.RootElement.EnumerateArray())
            {
                if (el.ValueKind != JsonValueKind.Object) continue;
                if (!el.TryGetProperty("ts_code", out var codeEl)) continue;
                var code = (codeEl.GetString() ?? "").Trim();
                if (!code.EndsWith(".NH", StringComparison.OrdinalIgnoreCase)) continue;
                var name = el.TryGetProperty("name", out var nameEl) ? (nameEl.GetString() ?? code).Trim() : code;
                list.Add(new Dictionary<string, string>
                {
                    ["code"] = code,
                    ["name"] = name,
                    ["short"] = StripIndexName(name)
                });
            }
        }
    }
    catch
    {
        // 上游不可用/不支持 market 参数时静默回退到缓存
    }
    return list;
}

string ProjectRoot()
{
    var d = AppContext.BaseDirectory;
    while (!File.Exists(Path.Combine(d, "Program.cs")))
    {
        var parent = Directory.GetParent(d);
        if (parent == null) break;
        d = parent.FullName;
    }
    return d;
}

(Dictionary<string, string> updated, List<Dictionary<string, string>> items) LoadNhListCache()
{
    var meta = new Dictionary<string, string>();
    var items = new List<Dictionary<string, string>>();
    if (!File.Exists(nhListCachePath)) return (meta, items);
    try
    {
        using var doc = JsonDocument.Parse(File.ReadAllText(nhListCachePath, Encoding.UTF8));
        var root = doc.RootElement;
        if (root.TryGetProperty("updated", out var u)) meta["updated"] = u.GetString() ?? "";
        if (root.TryGetProperty("source", out var s)) meta["source"] = s.GetString() ?? "";
        if (root.TryGetProperty("items", out var arr) && arr.ValueKind == JsonValueKind.Array)
        {
            foreach (var el in arr.EnumerateArray())
            {
                var code = el.TryGetProperty("code", out var c) ? (c.GetString() ?? "") : "";
                if (code == "") continue;
                var name = el.TryGetProperty("name", out var n) ? (n.GetString() ?? code) : code;
                var shortName = el.TryGetProperty("short", out var sh) ? (sh.GetString() ?? StripIndexName(name)) : StripIndexName(name);
                items.Add(new Dictionary<string, string> { ["code"] = code, ["name"] = name, ["short"] = shortName });
            }
        }
    }
    catch { }
    return (meta, items);
}

void SaveNhListCache(List<Dictionary<string, string>> items)
{
    try
    {
        Directory.CreateDirectory(Path.GetDirectoryName(nhListCachePath)!);
        var payload = new Dictionary<string, object>
        {
            ["updated"] = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss"),
            ["source"] = "tushare.index_basic(market=NH)",
            ["items"] = items
        };
        File.WriteAllText(nhListCachePath, JsonSerializer.Serialize(payload, new JsonSerializerOptions { WriteIndented = true, Encoder = System.Text.Encodings.Web.JavaScriptEncoder.UnsafeRelaxedJsonEscaping }), Encoding.UTF8);
    }
    catch { }
}

// 指数列表：refresh=1/true 强制访问上游，否则优先用缓存（缓存缺失时才访问上游）
app.MapGet("/nh_index_list", async (string? refresh) =>
{
    var force = refresh == "1" || string.Equals(refresh, "true", StringComparison.OrdinalIgnoreCase);
    if (force)
    {
        var live = await FetchNhListFromUpstreamAsync();
        if (live.Count > 0)
        {
            SaveNhListCache(live);
            return Results.Json(new { success = true, source = "live", count = live.Count, updated = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss"), items = live });
        }
    }
    var (meta, cached) = LoadNhListCache();
    if (cached.Count > 0)
        return Results.Json(new { success = true, source = "cache", count = cached.Count, updated = meta.GetValueOrDefault("updated", ""), items = cached });

    var live2 = await FetchNhListFromUpstreamAsync();
    if (live2.Count > 0)
    {
        SaveNhListCache(live2);
        return Results.Json(new { success = true, source = "live", count = live2.Count, updated = DateTime.Now.ToString("yyyy-MM-dd HH:mm:ss"), items = live2 });
    }
    return Results.Json(new { success = false, count = 0, items = Array.Empty<object>(), error = "无法获取南华指数列表：行情服务(localhost:5000)不支持 market=NH，且本地无缓存文件 DATA/南华指数列表.json" });
});

// 原始数据列表：扫描 DATA/原始数据/A{周期}min/<交易所>/<代码>/<代码>.csv，名称沿用南华指数列表
app.MapGet("/raw_list", () =>
{
    var root = Path.Combine(ProjectRoot(), "DATA", "原始数据");
    if (!Directory.Exists(root))
        return Results.Json(new { success = false, count = 0, items = Array.Empty<object>(), error = "目录不存在: " + root });

    var (_, nhItems) = LoadNhListCache();
    var nameMap = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
    foreach (var it in nhItems)
    {
        if (!it.TryGetValue("code", out var nc) || string.IsNullOrEmpty(nc)) continue;
        var baseCode = nc.EndsWith(".NH", StringComparison.OrdinalIgnoreCase) ? nc[..^3] : nc;
        var nm = it.TryGetValue("short", out var sh) && !string.IsNullOrEmpty(sh) ? sh
               : (it.TryGetValue("name", out var nm2) ? nm2 : "");
        if (!string.IsNullOrEmpty(nm)) nameMap[baseCode] = nm;
    }

    var map = new Dictionary<string, SortedSet<int>>(StringComparer.OrdinalIgnoreCase);
    foreach (var periodDir in Directory.GetDirectories(root))
    {
        var m = System.Text.RegularExpressions.Regex.Match(Path.GetFileName(periodDir), @"^A(\d+)min$", System.Text.RegularExpressions.RegexOptions.IgnoreCase);
        if (!m.Success) continue;
        var period = int.Parse(m.Groups[1].Value);
        foreach (var exchDir in Directory.GetDirectories(periodDir))
        foreach (var codeDir in Directory.GetDirectories(exchDir))
        {
            var code = Path.GetFileName(codeDir);
            if (!File.Exists(Path.Combine(codeDir, code + ".csv"))) continue;
            if (!map.TryGetValue(code, out var set)) { set = new SortedSet<int>(); map[code] = set; }
            set.Add(period);
        }
    }

    var items = map.OrderBy(kv => kv.Key, StringComparer.OrdinalIgnoreCase).Select(kv => new
    {
        code = kv.Key,
        name = nameMap.TryGetValue(kv.Key, out var nm) ? nm : "",
        shortName = nameMap.TryGetValue(kv.Key, out var nm3) ? nm3 : "",
        periods = kv.Value.ToArray()
    }).ToArray();

    return Results.Json(new { success = true, count = items.Length, items });
});

// 原始数据K线：code=ZN&period=120
app.MapGet("/raw_bars", (string code, string? period, string? start_date, string? end_date) =>
{
    var p = string.IsNullOrWhiteSpace(period) ? "120" : period.Trim();
    if (!int.TryParse(p, out var pInt))
        return Results.Json(new { success = false, error = "周期无效: " + p });

    var periodDir = Path.Combine(ProjectRoot(), "DATA", "原始数据", "A" + pInt + "min");
    if (!Directory.Exists(periodDir))
        return Results.Json(new { success = false, error = "原始数据无 " + pInt + " 分钟周期（缺少目录 " + periodDir + "）" });

    var hits = Directory.GetDirectories(periodDir)
        .SelectMany(e => Directory.GetDirectories(e))
        .Where(d => string.Equals(Path.GetFileName(d), code, StringComparison.OrdinalIgnoreCase))
        .ToList();
    if (hits.Count == 0)
        return Results.Json(new { success = false, error = "原始数据中找不到代码 " + code + "（" + pInt + "分钟）" });

    var file = Path.Combine(hits[0], Path.GetFileName(hits[0]) + ".csv");
    if (!File.Exists(file))
        return Results.Json(new { success = false, error = "CSV 不存在: " + file });

    var start = string.IsNullOrWhiteSpace(start_date) ? "19000101" : start_date.Replace("-", "");
    var end = string.IsNullOrWhiteSpace(end_date) ? "29991231" : end_date.Replace("-", "");
    var rows = new List<object>();
    using (var fs = new FileStream(file, FileMode.Open, FileAccess.Read, FileShare.ReadWrite))
    using (var sr = new StreamReader(fs, Encoding.UTF8))
    {
        sr.ReadLine();
        string? line;
        while ((line = sr.ReadLine()) != null)
        {
            if (line.Length == 0) continue;
            var cols = line.Split(',');
            if (cols.Length < 6) continue;
            var dt = cols[0];
            var dkey = dt.Length >= 10 ? dt[..10].Replace("-", "") : dt;
            if (string.Compare(dkey, start, StringComparison.Ordinal) < 0) continue;
            if (string.Compare(dkey, end, StringComparison.Ordinal) > 0) continue;
            if (!double.TryParse(cols[1], out var o)) continue;
            if (!double.TryParse(cols[2], out var h)) continue;
            if (!double.TryParse(cols[3], out var l)) continue;
            if (!double.TryParse(cols[4], out var c)) continue;
            _ = double.TryParse(cols[5], out var v);
            rows.Add(new { trade_date = dt, open = o, high = h, low = l, close = c, vol = v });
        }
    }
    return Results.Json(new { success = true, code, period = pInt, count = rows.Count, file, data = rows });
});

// 统一K线接口：period=D 日线（走上游 Tushare）；5/15/30/60/120 读本地 RealtimeStore
app.MapGet("/index_bars", async (string ts_code, string? period, string? start_date, string? end_date) =>
{
    var p = string.IsNullOrWhiteSpace(period) ? "D" : period.Trim().ToUpperInvariant();
    var allowed = new[] { "D", "5", "15", "30", "60", "120" };
    if (Array.IndexOf(allowed, p) < 0)
        return Results.Json(new { success = false, period = p, error = "不支持的周期: " + p + "（可选 D/5/15/30/60/120）" });

    var start = string.IsNullOrWhiteSpace(start_date) ? "20101001" : start_date.Replace("-", "");
    var end = string.IsNullOrWhiteSpace(end_date) ? DateTime.Now.ToString("yyyyMMdd") : end_date.Replace("-", "");

    // 分钟周期：读本地分钟K线存储，不再请求上游
    if (p != "D")
    {
        if (!int.TryParse(start, out var startInt)) startInt = 20101001;
        if (!int.TryParse(end, out var endInt)) endInt = int.Parse(DateTime.Now.ToString("yyyyMMdd"));

        var localData = RealtimeStore.GetBars(ts_code, int.Parse(p))
            .Where(b => { var d = int.Parse(b.T.ToString("yyyyMMdd")); return d >= startInt && d <= endInt; })
            .Select(b => new
            {
                trade_date = b.T.ToString("yyyy-MM-dd HH:mm"),
                open = b.O,
                high = b.H,
                low = b.L,
                close = b.C,
                vol = 0,
                amount = 0
            })
            .ToArray();

        if (localData.Length == 0)
            return Results.Json(new
            {
                success = false,
                period = p,
                count = 0,
                error = $"本地暂无 {ts_code} 的 {p} 分钟数据：实时采集器尚未收到行情（采集状态见 /rt_status）",
                data = Array.Empty<object>()
            });

        return Results.Json(new { success = true, period = p, count = localData.Length, source = "local", data = localData });
    }

    var code = Uri.EscapeDataString(ts_code);

    var url = p == "D"
        ? $"http://localhost:5000/index_daily?ts_code={code}&start_date={start}&end_date={end}"
        : $"http://localhost:5000/pro_bar?ts_code={code}&start_date={start}&end_date={end}&asset=I&freq={p}min&ma=0";

    using var http = new HttpClient { Timeout = TimeSpan.FromSeconds(60) };
    try
    {
        var raw = await http.GetStringAsync(url);
        using var doc = JsonDocument.Parse(raw);
        var arr = doc.RootElement.Clone(); // Clone 脱离 JsonDocument 生命周期，避免返回后被释放
        var n = arr.ValueKind == JsonValueKind.Array ? arr.GetArrayLength() : 0;

        // 日线：把官网实时报价合并成"今天"这根日K（开=当日首价，高/低=日内极值，收=最新价）
        if (p == "D" && arr.ValueKind == JsonValueKind.Array)
        {
            var todayKey = DateTime.Now.ToString("yyyyMMdd");
            var todayEnd = end;
            var live = RealtimeStore.GetBars(ts_code, 1440)
                .LastOrDefault(b => b.T.ToString("yyyyMMdd") == todayKey);

            var list = new List<Dictionary<string, object?>>();
            foreach (var item in arr.EnumerateArray())
            {
                var dict = new Dictionary<string, object?>();
                foreach (var prop in item.EnumerateObject())
                    dict[prop.Name] = prop.Value.ValueKind == JsonValueKind.Number
                        ? (object?)prop.Value.GetDouble()
                        : prop.Value.ToString();
                list.Add(dict);
            }

            if (live != null && string.Compare(todayKey, todayEnd, StringComparison.Ordinal) <= 0)
            {
                var last = list.LastOrDefault();
                var lastDate = last != null && last.TryGetValue("trade_date", out var ld) ? (ld?.ToString() ?? "") : "";
                if (last != null && lastDate == todayKey)
                {
                    last["open"] = live.O;
                    last["high"] = Math.Max(live.H, last.TryGetValue("high", out var lh) && lh is double dh ? dh : live.H);
                    last["low"] = Math.Min(live.L, last.TryGetValue("low", out var ll) && ll is double dl ? dl : live.L);
                    last["close"] = live.C;
                }
                else
                {
                    var preClose = last != null && last.TryGetValue("close", out var pc) && pc is double pcd ? pcd : live.O;
                    list.Add(new Dictionary<string, object?>
                    {
                        ["ts_code"] = ts_code,
                        ["trade_date"] = todayKey,
                        ["open"] = live.O,
                        ["high"] = live.H,
                        ["low"] = live.L,
                        ["close"] = live.C,
                        ["pre_close"] = preClose,
                        ["vol"] = 0,
                        ["amount"] = 0
                    });
                }
            }

            if (list.Count == 0)
                return Results.Json(new { success = false, period = p, count = 0, error = "该指数在所选区间无日线数据", data = Array.Empty<object>() });
            return Results.Json(new { success = true, period = p, count = list.Count, data = list });
        }

        if (n == 0)
        {
            var err = p == "D"
                ? "该指数在所选区间无日线数据"
                : $"上游未返回{p}分钟数据：行情服务(localhost:5000)的分钟接口不可用或账号无分钟权限";
            return Results.Json(new { success = false, period = p, count = 0, error = err, data = arr });
        }
        return Results.Json(new { success = true, period = p, count = n, data = arr });
    }
    catch (TaskCanceledException)
    {
        return Results.Json(new { success = false, period = p, error = "数据源(localhost:5000)超时，请确认行情服务已启动" });
    }
    catch (Exception ex)
    {
        var msg = p == "D"
            ? ex.Message
            : $"获取{p}分钟数据失败：行情服务(localhost:5000)的分钟接口不可用或账号无分钟权限（{ex.Message}）";
        return Results.Json(new { success = false, period = p, error = msg });
    }
});

// 实时保存：把最新K线增量写入 DATA/实时行情/<code>_<period>.csv（按时间戳去重、覆盖最后未完成K线）
app.MapPost("/realtime_save", async (HttpContext ctx) =>
{
    using var reader = new StreamReader(ctx.Request.Body);
    var body = await reader.ReadToEndAsync();
    using var doc = JsonDocument.Parse(body);
    var root = doc.RootElement;

    var code = root.GetProperty("code").GetString() ?? "unknown";
    var period = root.TryGetProperty("period", out var pEl) ? (pEl.GetString() ?? "D") : "D";
    foreach (var ch in Path.GetInvalidFileNameChars()) { code = code.Replace(ch, '_'); period = period.Replace(ch, '_'); }

    var dir = Path.Combine(GetProjDir(), "DATA", "实时行情");
    Directory.CreateDirectory(dir);
    var file = Path.Combine(dir, $"{code}_{period}.csv");

    var rows = new Dictionary<string, string[]>();
    if (File.Exists(file))
    {
        foreach (var line in File.ReadAllLines(file, Encoding.UTF8).Skip(1))
        {
            var parts = line.TrimEnd('\r').Split(',');
            if (parts.Length < 5 || parts[0] == "") continue;
            rows[parts[0]] = parts;
        }
    }

    var added = 0;
    var updated = 0;
    if (root.TryGetProperty("rows", out var rowsEl) && rowsEl.ValueKind == JsonValueKind.Array)
    {
        string Cell(JsonElement it, string key)
        {
            if (!it.TryGetProperty(key, out var v)) return "";
            return v.ValueKind switch
            {
                JsonValueKind.Number => v.GetDouble().ToString("F4"),
                JsonValueKind.String => v.GetString() ?? "",
                _ => ""
            };
        }
        foreach (var it in rowsEl.EnumerateArray())
        {
            if (it.ValueKind != JsonValueKind.Object) continue;
            var t = Cell(it, "t");
            if (t == "") continue;
            var row = new[] { t, Cell(it, "o"), Cell(it, "h"), Cell(it, "l"), Cell(it, "c") };
            if (rows.ContainsKey(t)) { rows[t] = row; updated++; }
            else { rows[t] = row; added++; }
        }
    }

    var sb = new StringBuilder("\uFEFF时间,开盘价,最高价,最低价,收盘价\r\n");
    foreach (var kv in rows.OrderBy(k => k.Key, StringComparer.Ordinal))
        sb.AppendLine(string.Join(",", kv.Value));
    await File.WriteAllTextAsync(file, sb.ToString(), Encoding.UTF8);

    return Results.Json(new { success = true, code, period, file = Path.GetFileName(file), path = dir, total = rows.Count, added, updated });
});

// rt status + ingest
app.MapGet("/rt_status", () => Results.Json(RealtimeStore.Status()));

app.MapPost("/rt_ingest", async (HttpContext ctx) =>
{
    using var reader = new StreamReader(ctx.Request.Body);
    var body = await reader.ReadToEndAsync();
    return Results.Json(RealtimeStore.Ingest(body));
});

// init local realtime store + collector
RealtimeStore.Init(GetProjDir());
NhCollector.Start(GetProjDir());

app.Run();
