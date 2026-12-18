using System.Buffers.Binary;
using System.Globalization;
using System.Net;
using System.Security.Authentication;
using System.Net.WebSockets;
using System.Text;
using System.Text.Json;
using Org.BouncyCastle.Crypto.Engines;
using Org.BouncyCastle.Crypto.Modes;
using Org.BouncyCastle.Crypto.Paddings;
using Org.BouncyCastle.Crypto.Parameters;

// 南华官网 WebSocket 实时行情采集器。
public static class NhCollector
{
    const string Gateway = "wss://ipv46hqgatewaycr.nanhua.net:9443/gateway";
    static readonly object _startLock = new();
    static readonly CancellationTokenSource _stop = new();
    static Task? _worker;
    static volatile string _state = "未启动";
    static Dictionary<string, string> _remoteToLocal = new(StringComparer.OrdinalIgnoreCase);
    static string[] _remoteCodes = Array.Empty<string>();
    static bool _useBase64Token;
    static int _seq;
    static int _subscribed;
    static long _quoteCount;
    static string _lastQuote = "";
    static string _warning = "";
    static string _authMode = "";
    static string _cookieNote = "";

    public static string State => _state;

    public static void Start(string projDir)
    {
        lock (_startLock)
        {
            if (_worker != null) return;
            LoadCodes(projDir);
            RunSelfTest();
            _worker = Task.Run(() => RunAsync(_stop.Token));
        }
    }

    static void LoadCodes(string projDir)
    {
        var map = new Dictionary<string, string>(StringComparer.OrdinalIgnoreCase);
        var codes = new List<string>();
        var file = Path.Combine(projDir, "DATA", "南华指数列表.json");
        try
        {
            if (File.Exists(file))
            {
                using var doc = JsonDocument.Parse(File.ReadAllText(file, Encoding.UTF8));
                if (doc.RootElement.TryGetProperty("items", out var items) && items.ValueKind == JsonValueKind.Array)
                {
                    foreach (var item in items.EnumerateArray())
                    {
                        if (!item.TryGetProperty("code", out var codeEl)) continue;
                        var local = (codeEl.GetString() ?? "").Trim();
                        if (local == "") continue;
                        var remote = local.EndsWith(".NH", StringComparison.OrdinalIgnoreCase)
                            ? local[..^3] + "_NH"
                            : local;
                        if (map.TryAdd(remote, local)) codes.Add(remote);
                    }
                }
            }
        }
        catch (Exception ex)
        {
            _warning = "读取指数列表失败：" + ex.Message;
        }

        if (codes.Count == 0)
        {
            codes.Add("NHCI");
            map["NHCI"] = "NHCI";
        }
        _remoteToLocal = map;
        _remoteCodes = codes.ToArray();
    }

    static async Task RunAsync(CancellationToken ct)
    {
        while (!ct.IsCancellationRequested)
        {
            var authenticated = false;
            try
            {
                var wsCookieJar = await WarmupAsync(ct);
                using var ws = new ClientWebSocket();
                if (wsCookieJar.Count > 0) ws.Options.Cookies = wsCookieJar;
                ws.Options.SetRequestHeader("Origin", "https://webhq.nanhua.net");
                ws.Options.SetRequestHeader("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36");
                ws.Options.KeepAliveInterval = TimeSpan.FromSeconds(20);
                using (var connectCts = CancellationTokenSource.CreateLinkedTokenSource(ct))
                {
                    connectCts.CancelAfter(TimeSpan.FromSeconds(20));
                    _state = "连接中：" + Gateway;
                    // 注意：不能与 HttpMessageInvoker 同时使用，否则 SetRequestHeader/Cookies 会被拒绝
                    await ws.ConnectAsync(new Uri(Gateway), connectCts.Token);
                }

                _seq = 0;
                _subscribed = 0;
                _authMode = _useBase64Token ? "Base64文本" : "原始密文";
                _state = $"已连接，等待鉴权（{_authMode}）";
                using var sendGate = new SemaphoreSlim(1, 1);
                var auth = await AuthenticateAsync(ws, sendGate, ct);
                if (!auth.Success)
                {
                    if (!_useBase64Token)
                    {
                        _useBase64Token = true;
                        _state = "鉴权失败（原始密文）：" + auth.Error + "；改用Base64文本重试";
                        await Task.Delay(TimeSpan.FromSeconds(1), ct);
                    }
                    else
                    {
                        _useBase64Token = false;
                        _state = "鉴权失败（Base64文本）：" + auth.Error + "；60秒后重连";
                        await Task.Delay(TimeSpan.FromSeconds(60), ct);
                    }
                    continue;
                }

                authenticated = true;
                _warning = "";
                _state = $"已鉴权（{_authMode}），正在订阅 {_remoteCodes.Length} 个代码";
                for (var offset = 0; offset < _remoteCodes.Length; offset += 30)
                {
                    var batch = _remoteCodes.Skip(offset).Take(30).ToArray();
                    await SendFrameAsync(ws, sendGate, BuildSubscription(batch), ct);
                }
                _subscribed = _remoteCodes.Length;
                UpdateLiveState();

                using var connectionCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
                var heartbeat = HeartbeatLoop(ws, sendGate, connectionCts);
                try
                {
                    while (!connectionCts.IsCancellationRequested)
                    {
                        var frame = await ReceiveMessageAsync(ws, connectionCts.Token);
                        if (frame.Length == 0) continue;
                        try
                        {
                            ProcessFrame(frame);
                        }
                        catch (Exception ex)
                        {
                            _warning = "单帧解析失败（已忽略）：" + ex.Message;
                            UpdateLiveState();
                        }
                    }
                }
                finally
                {
                    connectionCts.Cancel();
                    try { await heartbeat; } catch { }
                }

                if (!ct.IsCancellationRequested)
                {
                    _state = "连接已关闭，5秒后重连";
                    await Task.Delay(TimeSpan.FromSeconds(5), ct);
                }
            }
            catch (OperationCanceledException) when (ct.IsCancellationRequested)
            {
                break;
            }
            catch (Exception ex)
            {
                var detail = authenticated && _warning.StartsWith("心跳失败", StringComparison.Ordinal)
                    ? _warning
                    : ex.Message;
                _state = (authenticated ? "连接异常：" : "连接/鉴权异常：") + detail + "；5秒后重连";
                try { await Task.Delay(TimeSpan.FromSeconds(5), ct); }
                catch (OperationCanceledException) { break; }
            }
        }
        _state = "已停止";
    }

    // Cookie 预热：与官网一致，先访问 qryCodeMargin，把 Set-Cookie 带入 WS 握手
    static async Task<CookieContainer> WarmupAsync(CancellationToken ct)
    {
        var jar = new CookieContainer();
        try
        {
            using var handler = new HttpClientHandler
            {
                SslProtocols = SslProtocols.Tls12,
                UseCookies = true,
                CookieContainer = jar,
                AllowAutoRedirect = true
            };
            using var client = new HttpClient(handler) { Timeout = TimeSpan.FromSeconds(20) };
            client.DefaultRequestHeaders.TryAddWithoutValidation("Origin", "https://webhq.nanhua.net");
            client.DefaultRequestHeaders.TryAddWithoutValidation("User-Agent", "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36");
            using var content = new StringContent("{}", Encoding.UTF8, "application/json");
            using var resp = await client.PostAsync("https://ipv46hqgatewaycr.nanhua.net:9443/qryCodeMargin", content, ct);
            _cookieNote = "预热状态码=" + (int)resp.StatusCode + "；cookie数=" + jar.GetCookies(new Uri("https://ipv46hqgatewaycr.nanhua.net:9443/")).Count;
        }
        catch (Exception ex)
        {
            _cookieNote = "Cookie预热失败：" + ex.Message;
        }
        Console.WriteLine("[warmup] " + _cookieNote);
        return jar;
    }

    static async Task<(bool Success, string Error)> AuthenticateAsync(
        ClientWebSocket ws, SemaphoreSlim sendGate, CancellationToken ct)
    {
        var token = CreateToken();
        if (_useBase64Token)
            token = Encoding.ASCII.GetBytes(Convert.ToBase64String(token));

        // AuthReq 必须包在 QuotationRequest 的字段5(auth) 里：
        // 08 20 10 00 22 2e 2a 2c 0a 08 nhwebquo 12 20 <token>
        var authReq = new ProtoWriter();
        authReq.WriteString(1, "nhwebquo");
        authReq.WriteBytes(2, token);
        var authHolder = new ProtoWriter();
        authHolder.WriteMessage(5, authReq.ToArray());
        var authFrame = BuildEnvelope(32, 0, authHolder.ToArray());
        await SendFrameAsync(ws, sendGate, authFrame, ct);
        Array.Clear(token, 0, token.Length);

        using var timeoutCts = CancellationTokenSource.CreateLinkedTokenSource(ct);
        timeoutCts.CancelAfter(TimeSpan.FromSeconds(20));
        while (!timeoutCts.IsCancellationRequested)
        {
            byte[] frame;
            try
            {
                frame = await ReceiveMessageAsync(ws, timeoutCts.Token);
            }
            catch (OperationCanceledException) when (!ct.IsCancellationRequested)
            {
                return (false, "等待鉴权响应超时");
            }

            OuterMessage outer;
            try
            {
                outer = ParseOuter(frame);
            }
            catch (Exception ex)
            {
                _warning = "鉴权帧解析失败（已忽略）：" + ex.Message;
                continue;
            }

            foreach (var response in outer.Responses)
            {
                if (response.AuthPresent) return (true, "");
                if (outer.MsgId == 32)
                    return (false, FormatServerError(outer, response));
            }
            if (outer.MsgId == 32)
                return (false, "auth响应未包含response.auth" + FormatOuterError(outer));
        }
        return (false, "等待鉴权响应超时");
    }

    static byte[] CreateToken()
    {
        var plain = "funbirdnhwebquo" +
            DateTimeOffset.UtcNow.ToUnixTimeMilliseconds().ToString(CultureInfo.InvariantCulture);
        var output = EncryptToken(plain);
        if (output.Length != 32) throw new InvalidOperationException("鉴权密文长度不是32字节");
        return output;
    }

    // 官网前端使用 Blowfish(8字节块/16轮/CBC/PKCS5)，key 16字节，iv 8字节
    static byte[] EncryptToken(string plainText)
    {
        var key = Encoding.UTF8.GetBytes("6eZYTeUf4{A3ZyG>");
        var iv = Encoding.UTF8.GetBytes("4W!?EEPb");
        var plain = Encoding.UTF8.GetBytes(plainText);
        var cipher = new PaddedBufferedBlockCipher(new CbcBlockCipher(new BlowfishEngine()), new Pkcs7Padding());
        cipher.Init(true, new ParametersWithIV(new KeyParameter(key), iv));
        var output = new byte[cipher.GetOutputSize(plain.Length)];
        var length = cipher.ProcessBytes(plain, 0, plain.Length, output, 0);
        length += cipher.DoFinal(output, length);
        if (length != output.Length) Array.Resize(ref output, length);
        return output;
    }

    // 已知答案测试：用官网实测的固定明文校验本地 Blowfish 是否与官网实现一致
    const string KatPlain = "funbirdnhwebquo1700000000000";

    static void RunSelfTest()
    {
        try
        {
            var actual = BitConverter.ToString(EncryptToken(KatPlain)).Replace("-", "").ToLowerInvariant();
            var expected = "3ada72ca9d74ded6ec03e787d4c1c26cc3bba13604d8dc38fe95c5233cde1bb5";
            var match = actual == expected;
            // 用固定 token 拼一帧鉴权报文，便于与官网帧做字节级比对
            var katToken = EncryptToken(KatPlain);
            var authReqProbe = new ProtoWriter();
            authReqProbe.WriteString(1, "nhwebquo");
            authReqProbe.WriteBytes(2, katToken);
            var holderProbe = new ProtoWriter();
            holderProbe.WriteMessage(5, authReqProbe.ToArray());
            var frameHex = BitConverter.ToString(BuildEnvelope(32, 0, holderProbe.ToArray())).Replace("-", " ").ToLowerInvariant();
            var text = (match ? "MATCH" : "MISMATCH") + Environment.NewLine +
                       "expected=" + expected + Environment.NewLine +
                       "actual  =" + actual + Environment.NewLine +
                       "base64  =" + Convert.ToBase64String(EncryptToken(KatPlain)) + Environment.NewLine +
                       "authFrame=" + frameHex + Environment.NewLine;
            File.WriteAllText(Path.Combine(Path.GetTempPath(), "nh_token_selftest.txt"), text, Encoding.UTF8);
            _warning = match ? "" : "加密实现与官网不一致（见nh_token_selftest.txt）";
        }
        catch (Exception ex)
        {
            _warning = "加密自检失败：" + ex.Message;
        }
    }

    static byte[] BuildSubscription(string[] codes)
    {
        var request = new ProtoWriter();
        foreach (var code in codes) request.WriteString(1, code);
        request.WritePackedInt32(2, new[] { 0 });
        return BuildEnvelope(18, NextSeq(), request.ToArray());
    }

    static byte[] BuildEnvelope(int msgId, int seq, byte[]? request = null)
    {
        var outer = new ProtoWriter();
        outer.WriteInt32(1, msgId);
        outer.WriteSInt32(2, seq);
        if (request != null) outer.WriteMessage(4, request);
        return outer.ToArray();
    }

    static int NextSeq() => Interlocked.Increment(ref _seq);

    static async Task SendFrameAsync(ClientWebSocket ws, SemaphoreSlim gate, byte[] frame, CancellationToken ct)
    {
        await gate.WaitAsync(ct);
        try
        {
            await ws.SendAsync(frame, WebSocketMessageType.Binary, true, ct);
        }
        finally
        {
            gate.Release();
        }
    }

    static async Task HeartbeatLoop(ClientWebSocket ws, SemaphoreSlim sendGate, CancellationTokenSource connectionCts)
    {
        var ct = connectionCts.Token;
        try
        {
            while (!ct.IsCancellationRequested)
            {
                await Task.Delay(TimeSpan.FromSeconds(5), ct);
                // 与官网一致：心跳也带一个空的 request 字段（22 00）
                await SendFrameAsync(ws, sendGate, BuildEnvelope(16, NextSeq(), Array.Empty<byte>()), ct);
            }
        }
        catch (OperationCanceledException) when (ct.IsCancellationRequested) { }
        catch (Exception ex)
        {
            _warning = "心跳失败：" + ex.Message;
            UpdateLiveState();
            connectionCts.Cancel();
        }
    }

    static async Task<byte[]> ReceiveMessageAsync(ClientWebSocket ws, CancellationToken ct)
    {
        using var ms = new MemoryStream();
        var buffer = new byte[64 * 1024];
        while (true)
        {
            var result = await ws.ReceiveAsync(buffer, ct);
            if (result.MessageType == WebSocketMessageType.Close)
                throw new IOException("服务器关闭WebSocket：" + ws.CloseStatus + " " + ws.CloseStatusDescription);
            if (result.MessageType != WebSocketMessageType.Binary)
                throw new InvalidDataException("收到非二进制WebSocket帧");
            ms.Write(buffer, 0, result.Count);
            if (result.EndOfMessage) return ms.ToArray();
        }
    }

    static void ProcessFrame(byte[] frame)
    {
        var outer = ParseOuter(frame);
        var changed = false;
        foreach (var response in outer.Responses)
        {
            if (response.HasErrCode && response.ErrCode != 0)
            {
                _warning = $"服务端errCode={response.ErrCode}，msg={response.Msg}";
                changed = true;
            }
            foreach (var quote in response.Quotations)
            {
                if (string.IsNullOrWhiteSpace(quote.Code) || !quote.Last.HasValue) continue;
                var price = quote.Last.Value;
                if (price <= 0 || double.IsNaN(price) || double.IsInfinity(price)) continue;
                if (!_remoteToLocal.TryGetValue(quote.Code, out var localCode))
                {
                    localCode = quote.Code.EndsWith("_NH", StringComparison.OrdinalIgnoreCase)
                        ? quote.Code[..^3] + ".NH"
                        : quote.Code;
                }

                var time = DecodeQuoteTime(quote, out var timeWarning);
                if (timeWarning != "")
                {
                    _warning = timeWarning;
                    changed = true;
                }
                RealtimeStore.AddTick(localCode, time, price, "webhq.nanhua.net");
                Interlocked.Increment(ref _quoteCount);
                _lastQuote = $"{localCode}={price.ToString("0.####", CultureInfo.InvariantCulture)} @{time:yyyy-MM-dd HH:mm:ss}";
                changed = true;
            }
        }
        if (changed) UpdateLiveState();
    }

    static DateTime DecodeQuoteTime(Quotation quote, out string warning)
    {
        warning = "";
        try
        {
            if (quote.HasQuoteTime)
            {
                if (quote.QuoteTime >= 1_000_000_000_000UL && quote.QuoteTime <= 253_402_300_799_999UL)
                    return DateTimeOffset.FromUnixTimeMilliseconds((long)quote.QuoteTime).LocalDateTime;
                if (quote.QuoteTime >= 1_000_000_000UL && quote.QuoteTime <= 253_402_300_799UL)
                    return DateTimeOffset.FromUnixTimeSeconds((long)quote.QuoteTime).LocalDateTime;
            }
        }
        catch { }

        warning = $"{quote.Code} quoteTime={(quote.HasQuoteTime ? quote.QuoteTime.ToString() : "缺失")}无法识别，已使用本机时间";
        return DateTime.Now;
    }

    static void UpdateLiveState()
    {
        var text = $"已鉴权已订阅 {_subscribed} 个（{_authMode}）；真实报价 {Interlocked.Read(ref _quoteCount)} 条";
        if (_lastQuote != "") text += "；最近报价 " + _lastQuote;
        if (_warning != "") text += "；告警 " + _warning;
        _state = text;
    }

    static string FormatServerError(OuterMessage outer, QuotationResponse response)
    {
        var parts = new List<string> { "auth响应未包含response.auth" };
        if (response.HasErrCode) parts.Add("errCode=" + response.ErrCode);
        if (response.Msg != "") parts.Add("msg=" + response.Msg);
        if (outer.ErrMsg != "") parts.Add("errMsg=" + outer.ErrMsg);
        return string.Join("，", parts);
    }

    static string FormatOuterError(OuterMessage outer)
        => outer.ErrMsg == "" ? "" : "，errMsg=" + outer.ErrMsg;

    static OuterMessage ParseOuter(byte[] data)
    {
        var result = new OuterMessage();
        var reader = new ProtoReader(data);
        while (reader.TryReadField(out var field, out var wire))
        {
            switch ((field, wire))
            {
                case (1, 0): result.MsgId = (int)reader.ReadVarint(); break;
                case (2, 0): result.Seq = reader.ReadSInt32(); break;
                case (5, 2): result.Responses.Add(ParseResponse(reader.ReadBytes())); break;
                case (17, 2): result.ErrMsg = reader.ReadString(); break;
                default: reader.SkipField(wire); break;
            }
        }
        return result;
    }

    static QuotationResponse ParseResponse(byte[] data)
    {
        var result = new QuotationResponse();
        var reader = new ProtoReader(data);
        while (reader.TryReadField(out var field, out var wire))
        {
            switch ((field, wire))
            {
                case (1, 2): result.Quotations.Add(ParseQuotation(reader.ReadBytes())); break;
                case (3, 0):
                    result.ErrCode = reader.ReadSInt32();
                    result.HasErrCode = true;
                    break;
                case (5, 2):
                    reader.ReadBytes();
                    result.AuthPresent = true;
                    break;
                case (16, 2): result.Msg = reader.ReadString(); break;
                default: reader.SkipField(wire); break;
            }
        }
        return result;
    }

    static Quotation ParseQuotation(byte[] data)
    {
        var result = new Quotation();
        var reader = new ProtoReader(data);
        while (reader.TryReadField(out var field, out var wire))
        {
            switch ((field, wire))
            {
                case (1, 2): result.Code = reader.ReadString(); break;
                case (3, 1):
                    result.QuoteTime = reader.ReadFixed64();
                    result.HasQuoteTime = true;
                    break;
                case (7, 2): result.Last = ParseRealtimeLast(reader.ReadBytes()); break;
                default: reader.SkipField(wire); break;
            }
        }
        return result;
    }

    static double? ParseRealtimeLast(byte[] data)
    {
        double? last = null;
        var reader = new ProtoReader(data);
        while (reader.TryReadField(out var field, out var wire))
        {
            if (field == 1 && wire == 1) last = reader.ReadDouble();
            else reader.SkipField(wire);
        }
        return last;
    }

    sealed class OuterMessage
    {
        public int MsgId;
        public int Seq;
        public string ErrMsg = "";
        public List<QuotationResponse> Responses = new();
    }

    sealed class QuotationResponse
    {
        public int ErrCode;
        public bool HasErrCode;
        public bool AuthPresent;
        public string Msg = "";
        public List<Quotation> Quotations = new();
    }

    sealed class Quotation
    {
        public string Code = "";
        public ulong QuoteTime;
        public bool HasQuoteTime;
        public double? Last;
    }

    sealed class ProtoWriter
    {
        readonly MemoryStream _stream = new();

        public void WriteVarint(ulong value)
        {
            while (value >= 0x80)
            {
                _stream.WriteByte((byte)(value | 0x80));
                value >>= 7;
            }
            _stream.WriteByte((byte)value);
        }

        public void WriteInt32(int field, int value)
        {
            WriteKey(field, 0);
            WriteVarint(unchecked((uint)value));
        }

        public void WriteSInt32(int field, int value)
        {
            WriteKey(field, 0);
            WriteVarint((uint)((value << 1) ^ (value >> 31)));
        }

        public void WriteString(int field, string value)
            => WriteBytes(field, Encoding.UTF8.GetBytes(value));

        public void WriteMessage(int field, byte[] value) => WriteBytes(field, value);

        public void WriteBytes(int field, byte[] value)
        {
            WriteKey(field, 2);
            WriteVarint((ulong)value.Length);
            _stream.Write(value, 0, value.Length);
        }

        public void WritePackedInt32(int field, int[] values)
        {
            var packed = new ProtoWriter();
            foreach (var value in values) packed.WriteVarint(unchecked((uint)value));
            WriteBytes(field, packed.ToArray());
        }

        void WriteKey(int field, int wire) => WriteVarint((ulong)((field << 3) | wire));

        public byte[] ToArray() => _stream.ToArray();
    }

    sealed class ProtoReader
    {
        readonly byte[] _data;
        readonly int _end;
        int _pos;

        public ProtoReader(byte[] data)
        {
            _data = data;
            _end = data.Length;
        }

        public bool TryReadField(out int field, out int wire)
        {
            field = 0;
            wire = 0;
            if (_pos >= _end) return false;
            var key = ReadVarint();
            field = (int)(key >> 3);
            wire = (int)(key & 7);
            if (field <= 0) throw new InvalidDataException("非法Protobuf字段编号");
            return true;
        }

        public ulong ReadVarint()
        {
            ulong value = 0;
            for (var i = 0; i < 10; i++)
            {
                if (_pos >= _end) throw new EndOfStreamException("varint不完整");
                var b = _data[_pos++];
                if (i == 9 && b > 1) throw new InvalidDataException("varint溢出");
                value |= (ulong)(b & 0x7f) << (i * 7);
                if ((b & 0x80) == 0) return value;
            }
            throw new InvalidDataException("varint过长");
        }

        public int ReadSInt32()
        {
            var value = (uint)ReadVarint();
            return (int)(value >> 1) ^ -((int)value & 1);
        }

        public ulong ReadFixed64()
        {
            Require(8);
            var value = BinaryPrimitives.ReadUInt64LittleEndian(_data.AsSpan(_pos, 8));
            _pos += 8;
            return value;
        }

        public double ReadDouble() => BitConverter.Int64BitsToDouble(unchecked((long)ReadFixed64()));

        public byte[] ReadBytes()
        {
            var length = ReadLength();
            Require(length);
            var result = new byte[length];
            Buffer.BlockCopy(_data, _pos, result, 0, length);
            _pos += length;
            return result;
        }

        public string ReadString() => Encoding.UTF8.GetString(ReadBytes());

        public void SkipField(int wire)
        {
            switch (wire)
            {
                case 0: ReadVarint(); break;
                case 1: Skip(8); break;
                case 2: Skip(ReadLength()); break;
                case 5: Skip(4); break;
                default: throw new InvalidDataException("不支持的Protobuf wireType=" + wire);
            }
        }

        int ReadLength()
        {
            var length = ReadVarint();
            if (length > int.MaxValue) throw new InvalidDataException("Protobuf字段过长");
            return (int)length;
        }

        void Require(int count)
        {
            if (count < 0 || count > _end - _pos) throw new EndOfStreamException("Protobuf字段越界");
        }

        void Skip(int count)
        {
            Require(count);
            _pos += count;
        }
    }
}