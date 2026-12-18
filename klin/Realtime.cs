using System.Collections.Concurrent;
using System.Text;
using System.Text.Json;

public class Bar
{
    public DateTime T;
    public double O, H, L, C;
    public Bar(DateTime t, double p) { T = t; O = H = L = C = p; }
    public void Update(double p) { if (p > H) H = p; if (p < L) L = p; C = p; }
}

// 本地分钟K线存储：按价格 tick 聚合 5/15/30/60/120 分钟K线，并定时落盘到 DATA/实时行情/min
public static class RealtimeStore
{
    // 1440 = 日线（同样由实时 tick 聚合，用于把"今天"这根日K实时更新）
    public static readonly int[] Periods = { 5, 15, 30, 60, 120, 1440 };
    public static string DataDir = "", RawDir = "", MinDir = "";

    // code|period -> 按时间升序的K线；对每个 SortedDictionary 单独加锁
    static readonly ConcurrentDictionary<string, SortedDictionary<DateTime, Bar>> _bars = new();
    static readonly ConcurrentDictionary<string, DateTime> _lastTick = new();
    static readonly ConcurrentDictionary<string, double> _lastPrice = new();
    static readonly ConcurrentDictionary<string, string> _sources = new();
    static readonly ConcurrentDictionary<string, string> _errors = new();
    static readonly ConcurrentDictionary<string, byte> _dirty = new();
    static readonly object _rawLock = new();
    static Timer? _timer;
    static DateTime _updated = DateTime.MinValue;

    public static string IngestError = "body 需为 {code, price, time?} 或 {ticks:[{code, price, time?}]}，且 code 非空、price 非 0";

    static string Key(string code, int period) => code + "|" + period;

    static string SafeName(string s)
    {
        foreach (var ch in Path.GetInvalidFileNameChars()) s = s.Replace(ch, '_');
        return s;
    }

    static DateTime Bucket(DateTime t, int period)
    {
        var day = t.Date;
        var mins = (int)(t - day).TotalMinutes;
        return day.AddMinutes(mins / period * period);
    }

    static SortedDictionary<DateTime, Bar> GetDict(string code, int period)
        => _bars.GetOrAdd(Key(code, period), _ => new SortedDictionary<DateTime, Bar>());

    // 初始化：建立目录、加载已有分钟K线、启动 10 秒定时 Flush
    public static void Init(string projDir)
    {
        DataDir = Path.Combine(projDir, "DATA", "实时行情");
        RawDir = Path.Combine(DataDir, "raw");
        MinDir = Path.Combine(DataDir, "min");
        Directory.CreateDirectory(DataDir);
        Directory.CreateDirectory(RawDir);
        Directory.CreateDirectory(MinDir);

        LoadExisting();

        _timer ??= new Timer(_ => { try { Flush(); } catch { } }, null, 10000, 10000);
    }

    static void LoadExisting()
    {
        string[] files;
        try { files = Directory.GetFiles(MinDir, "*.csv"); }
        catch { return; }

        foreach (var file in files)
        {
            try
            {
                var name = Path.GetFileNameWithoutExtension(file);
                var idx = name.LastIndexOf('_');
                if (idx <= 0) continue;
                var code = name.Substring(0, idx);
                if (!int.TryParse(name.Substring(idx + 1), out var period)) continue;
                if (Array.IndexOf(Periods, period) < 0) continue;

                var dict = GetDict(code, period);
                lock (dict)
                {
                    foreach (var line in File.ReadAllLines(file, Encoding.UTF8))
                    {
                        var s = line.Trim().TrimStart('\uFEFF');
                        if (s == "" || s.StartsWith("时间")) continue;
                        var parts = s.Split(',');
                        if (parts.Length < 5) continue;
                        if (!DateTime.TryParse(parts[0], out var t)) continue;
                        if (!double.TryParse(parts[1], out var o)) continue;
                        if (!double.TryParse(parts[2], out var h)) continue;
                        if (!double.TryParse(parts[3], out var l)) continue;
                        if (!double.TryParse(parts[4], out var c)) continue;
                        dict[t] = new Bar(t, o) { H = h, L = l, C = c };
                    }
                }
            }
            catch { /* 单个文件损坏忽略 */ }
        }
    }

    // 追加一个行情 tick：写 raw 明细，并更新 5/15/30/60/120 周期当前桶
    public static void AddTick(string code, DateTime t, double price, string source)
    {
        if (string.IsNullOrWhiteSpace(code)) return;
        code = code.Trim();
        if (price <= 0 || double.IsNaN(price) || double.IsInfinity(price))
        {
            _errors[code] = "非法价格:" + price;
            return;
        }

        _lastTick[code] = t;
        _lastPrice[code] = price;
        _sources[code] = source ?? "";
        _updated = DateTime.Now;

        try
        {
            Directory.CreateDirectory(RawDir);
            var rawFile = Path.Combine(RawDir, SafeName(code) + ".csv");
            var line = t.ToString("yyyy-MM-dd HH:mm:ss") + "," + price.ToString("F4") + "\r\n";
            lock (_rawLock) File.AppendAllText(rawFile, line, Encoding.UTF8);
        }
        catch (Exception ex)
        {
            _errors[code] = "写raw失败:" + ex.Message;
        }

        foreach (var period in Periods)
        {
            var dict = GetDict(code, period);
            var key = Bucket(t, period);
            lock (dict)
            {
                if (dict.TryGetValue(key, out var bar)) bar.Update(price);
                else dict[key] = new Bar(key, price);
            }
            _dirty[Key(code, period)] = 0;
        }
    }

    // 处理 /rt_ingest 的 JSON body：{code, price, time?} 或 {ticks:[{code, price, time?}]}
    public static object Ingest(string bodyJson)
    {
        using var doc = JsonDocument.Parse(bodyJson);
        var root = doc.RootElement;

        var accepted = 0;
        if (root.ValueKind == JsonValueKind.Object && root.TryGetProperty("ticks", out var ticksEl)
            && ticksEl.ValueKind == JsonValueKind.Array)
        {
            foreach (var it in ticksEl.EnumerateArray())
            {
                if (!TryReadTick(it, out var c, out var pr)) continue;
                AddTick(c, ReadTickTime(it), pr, "ingest");
                accepted++;
            }
            return new { success = true, accepted };
        }

        if (!TryReadTick(root, out var code, out var price))
            return new { success = false, accepted = 0, error = IngestError };

        AddTick(code, ReadTickTime(root), price, "ingest");
        return new { success = true, accepted = 1 };
    }

    static bool TryReadTick(JsonElement it, out string code, out double price)
    {
        code = "";
        price = 0;
        if (it.ValueKind != JsonValueKind.Object) return false;
        if (it.TryGetProperty("code", out var cEl) && cEl.ValueKind == JsonValueKind.String)
            code = (cEl.GetString() ?? "").Trim();
        if (it.TryGetProperty("price", out var pEl))
        {
            if (pEl.ValueKind == JsonValueKind.Number) price = pEl.GetDouble();
            else if (pEl.ValueKind == JsonValueKind.String) double.TryParse(pEl.GetString(), out price);
        }
        return code != "" && price != 0;
    }

    static DateTime ReadTickTime(JsonElement it)
    {
        if (it.ValueKind == JsonValueKind.Object && it.TryGetProperty("time", out var tEl)
            && tEl.ValueKind == JsonValueKind.String)
        {
            var s = tEl.GetString() ?? "";
            if (DateTime.TryParse(s, out var t)) return t;
        }
        return DateTime.Now;
    }

    // 取某周期K线（时间升序）。周期非法返回空列表
    public static List<Bar> GetBars(string code, int period)
    {
        var list = new List<Bar>();
        if (string.IsNullOrWhiteSpace(code)) return list;
        if (Array.IndexOf(Periods, period) < 0) return list;
        if (!_bars.TryGetValue(Key(code.Trim(), period), out var dict)) return list;
        lock (dict) list.AddRange(dict.Values);
        return list;
    }

    static int Count(string code, int period)
    {
        if (!_bars.TryGetValue(Key(code, period), out var dict)) return 0;
        lock (dict) return dict.Count;
    }

    public static object Status()
    {
        var codes = _lastTick.Keys.OrderBy(k => k, StringComparer.Ordinal).Select(c => new
        {
            code = c,
            last_tick = _lastTick.TryGetValue(c, out var t) ? t.ToString("yyyy-MM-dd HH:mm:ss") : "",
            last_price = _lastPrice.TryGetValue(c, out var p) ? p : 0,
            source = _sources.TryGetValue(c, out var s) ? s : "",
            error = _errors.TryGetValue(c, out var e) ? e : "",
            bars_5 = Count(c, 5),
            bars_120 = Count(c, 120)
        }).ToArray();

        return new
        {
            collector = NhCollector.State,
            updated = _updated == DateTime.MinValue ? "" : _updated.ToString("yyyy-MM-dd HH:mm:ss"),
            ticked_codes = codes.Length,
            codes
        };
    }

    // 只重写被修改过的 min/{code}_{period}.csv，先写 .tmp 再覆盖
    public static void Flush()
    {
        if (MinDir == "") return;
        foreach (var dirtyKey in _dirty.Keys.ToArray())
        {
            if (!_dirty.TryRemove(dirtyKey, out _)) continue;
            var sep = dirtyKey.LastIndexOf('|');
            if (sep <= 0) continue;
            var code = dirtyKey.Substring(0, sep);
            if (!int.TryParse(dirtyKey.Substring(sep + 1), out var period)) continue;

            List<Bar> bars;
            if (_bars.TryGetValue(dirtyKey, out var dict))
            {
                lock (dict) bars = dict.Values.ToList();
            }
            else continue;

            var sb = new StringBuilder("\uFEFF时间,开盘,最高,最低,收盘\r\n");
            foreach (var b in bars)
                sb.Append(b.T.ToString("yyyy-MM-dd HH:mm")).Append(',')
                  .Append(b.O.ToString("F4")).Append(',')
                  .Append(b.H.ToString("F4")).Append(',')
                  .Append(b.L.ToString("F4")).Append(',')
                  .Append(b.C.ToString("F4")).Append("\r\n");

            var file = Path.Combine(MinDir, SafeName(code) + "_" + period + ".csv");
            var tmp = file + ".tmp";
            try
            {
                Directory.CreateDirectory(MinDir);
                File.WriteAllText(tmp, sb.ToString(), Encoding.UTF8);
                File.Move(tmp, file, true);
            }
            catch (Exception ex)
            {
                _errors[code] = "写min失败:" + ex.Message;
            }
        }
    }
}

