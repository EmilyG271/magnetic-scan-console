// x86 .NET Framework bridge. P/Invoke signatures obtained from installed YXLab metadata.
// Bluetooth discovery runs only when explicitly connecting without COM ports.
using System;
using System.Collections.Generic;
using System.Diagnostics;
using System.IO;
using System.Runtime.InteropServices;
using System.Text;
using System.Threading;
using System.Web.Script.Serialization;

class YixiBridge {
    [DllImport("kernel32.dll", CharSet=CharSet.Unicode, SetLastError=true)]
    static extern bool SetDllDirectory(string path);
    [DllImport("yxsensor.dll", CharSet=CharSet.Auto)] static extern ulong YXSConnect(ulong port);
    [DllImport("yxsensor.dll", CharSet=CharSet.Auto)] static extern bool YXSClose(ulong id);
    [DllImport("yxsensor.dll", CharSet=CharSet.Auto)]
    static extern bool YXSGetDevSN(ulong id, ref byte first, ref int count);
    [DllImport("yxsensor.dll", CharSet=CharSet.Auto)]
    static extern bool YXSGetDevModelName(ulong id, ref byte first, ref int count);
    [DllImport("yxsensor.dll", CharSet=CharSet.Auto)]
    static extern bool YXSSetRange(ulong id, byte range);
    [DllImport("yxsensor.dll", CharSet=CharSet.Auto)]
    static extern bool YXSGetSlopAndIntercept(ulong id, byte range, ref float slope, ref float intercept);
    [DllImport("yxsensor.dll", CharSet=CharSet.Auto)]
    static extern bool YXSSetSamplingPeriod(ulong id, uint period);
    [DllImport("yxsensor.dll", CharSet=CharSet.Auto)]
    static extern bool YXSStartReadADContinue(ulong id, byte packetCount, byte samplesPerPacket);
    [DllImport("yxsensor.dll", CharSet=CharSet.Auto)]
    static extern bool YXSFetchValues(ulong id, [Out, MarshalAs(UnmanagedType.LPArray, SizeParamIndex=2)] float[] values, ref int count);
    [DllImport("yxsensor.dll", CharSet=CharSet.Auto)]
    static extern uint YXSGetAllDevices([Out, MarshalAs(UnmanagedType.LPArray, SizeParamIndex=1)] ulong[] devices, ref uint count, byte mode);
    [DllImport("yxsensor.dll", CharSet=CharSet.Auto)]
    static extern bool BluetoothGetDevicesInfo(ref byte first);

    static ulong[] FindBluetoothSensors(string[] names) {
        // Match the discovery mode and buffer sizes used by YXLab.
        var found = new Dictionary<string, ulong>(StringComparer.OrdinalIgnoreCase);
        // A single discovery pass can see only a subset of the powered probes.
        // Accumulate identified addresses; do not substitute another sensor or zero data.
        for (int attempt = 0; attempt < 3 && found.Count < names.Length; attempt++) {
            uint count = 0;
            YXSGetAllDevices(new ulong[36], ref count, 4);
            byte[] buffer = new byte[40960];
            if (BluetoothGetDevicesInfo(ref buffer[0])) {
                int end = Array.IndexOf(buffer, (byte)0);
                if (end > 0) {
                    string json = Encoding.UTF8.GetString(buffer, 0, end);
                    var records = new JavaScriptSerializer().Deserialize<Dictionary<string,object>[]>(json);
                    foreach (var record in records) {
                        string name = Convert.ToString(record["bluetoothName"]);
                        if (Array.IndexOf(names, name) >= 0)
                            found[name] = Convert.ToUInt64(record["ullBluetoothAddress"]);
                    }
                }
            }
            if (found.Count < names.Length && attempt < 2) Thread.Sleep(500);
        }
        var addresses = new ulong[names.Length];
        var cached = new Dictionary<string,ulong>();
        string cachePath=Path.Combine(AppDomain.CurrentDomain.BaseDirectory,"bluetooth_devices.json");
        if (File.Exists(cachePath))
            cached=new JavaScriptSerializer().Deserialize<Dictionary<string,ulong>>(File.ReadAllText(cachePath));
        for (int i = 0; i < names.Length; i++) {
            if (!found.TryGetValue(names[i], out addresses[i]) || addresses[i] == 0) {
                // Previously verified identities only; connection and three-channel
                // fresh-sample validation remain mandatory after this fallback.
                if (!cached.TryGetValue(names[i],out addresses[i]) || addresses[i]==0)
                    throw new Exception("未找到蓝牙探头 " + names[i]);
            }
        }
        return addresses;
    }
    static readonly List<ulong> handles = new List<ulong>();
    static readonly float[] samples = new float[4096];
    const int SamplingHz = 10;
    // Verified in installed YXLab metadata: VoltageSensorRange.VoltRange_5V=1;
    // DeviceManager.AddDevice calls VoltSensor.Initial(port, 1, 10).
    const byte VoltageRange = 1;
    delegate bool TextReader(ulong id, ref byte first, ref int count);
    static string DeviceText(ulong id, TextReader read) {
        var bytes=new byte[4096]; int count=0;
        if (!read(id,ref bytes[0],ref count) || count<=0 || count>bytes.Length)
            throw new Exception("无法读取探头身份信息，未开始采样");
        int end=Array.IndexOf(bytes,(byte)0,0,count);
        return Encoding.UTF8.GetString(bytes,0,end>=0?end:count);
    }
    static object InitializeVoltage(ulong id, string label) {
        string serial=DeviceText(id,YXSGetDevSN);
        string model=DeviceText(id,YXSGetDevModelName);
        bool set=false;
        for(int attempt=0;attempt<3 && !set;attempt++) {
            set=YXSSetRange(id,VoltageRange);
            if(!set) Thread.Sleep(100);
        }
        if(!set) throw new Exception(label+" 无法初始化 5 V 电压量程");
        float slope=0,intercept=0;
        if(!YXSGetSlopAndIntercept(id,VoltageRange,ref slope,ref intercept) ||
           float.IsNaN(slope) || float.IsInfinity(slope) || slope==0 ||
           float.IsNaN(intercept) || float.IsInfinity(intercept))
            throw new Exception(label+" 无法读取有效的出厂电压换算参数；未写入任何标定");
        return new {label=label, serial=serial, model=model, range_index=VoltageRange,
            range_nominal_V=5, factory_voltage_slope=slope, factory_voltage_intercept=intercept,
            factory_calibration_action="read_only"};
    }

    static int Fetch(int channel) {
        int count = 0; // The installed YXLab uses a 4096-float array and initializes count to zero.
        if (!YXSFetchValues(handles[channel], samples, ref count)) return 0;
        if (count < 0 || count > samples.Length)
            throw new Exception("采样库返回的样本数量无效");
        return count;
    }

    static object ReadAfterDrain() {
        var watch = Stopwatch.StartNew();
        var values = new float[handles.Count];
        var received = new bool[handles.Count];
        var timings = new double[handles.Count][];
        var discarded = new int[handles.Count];
        for (int i = 0; i < handles.Count; i++) {
            discarded[i] = Fetch(i);
            timings[i] = new double[] {watch.Elapsed.TotalMilliseconds, 0};
        }
        int remaining = handles.Count;
        while (remaining > 0 && watch.ElapsedMilliseconds < 2500) {
            for (int i = 0; i < handles.Count; i++) {
                if (received[i]) continue;
                int count = Fetch(i);
                if (count == 0) continue;
                float latest = samples[count-1];
                if (float.IsNaN(latest) || float.IsInfinity(latest))
                    throw new Exception("通道 " + (i+1) + " 返回无效电压");
                if(Math.Abs(latest)>5.5f)
                    throw new Exception("通道 "+(i+1)+" 读数超出已设 5 V 量程："+latest+"；未作为有效电压保存，请重新初始化");
                values[i] = latest;
                timings[i][1] = watch.Elapsed.TotalMilliseconds;
                received[i] = true;
                remaining--;
            }
            if (remaining > 0) Thread.Sleep(20);
        }
        if (remaining > 0) {
            var missing = new List<string>();
            for (int i = 0; i < received.Length; i++) {
                if (!received[i]) missing.Add((i+1).ToString());
            }
            throw new Exception("等待连续采样超时，未收到通道 " + String.Join("、", missing.ToArray()) + " 的样本");
        }
        return new {ok=true, values=values, channel_elapsed_ms=timings, discarded_samples=discarded};
    }

    static void CloseAll() {
        foreach (ulong h in handles) { try { YXSClose(h); } catch { } }
        handles.Clear();
    }
    static object Dispatch(Dictionary<string,object> request) {
        string op = Convert.ToString(request["op"]);
        if (op == "hello") return new {ok=true, protocol=1, bits=IntPtr.Size*8, native_loaded=false};
        if (op == "discover") {
            string directory = Path.GetFullPath(Convert.ToString(request["sdk_dir"]));
            if (!File.Exists(Path.Combine(directory,"yxsensor.dll"))) throw new Exception("SDK DLL missing");
            if (!SetDllDirectory(directory)) throw new Exception("Cannot set SDK search directory");
            uint deviceCount=0;
            uint result=YXSGetAllDevices(new ulong[36],ref deviceCount,4);
            byte[] buffer=new byte[40960];
            bool available=BluetoothGetDevicesInfo(ref buffer[0]);
            int end=Array.IndexOf(buffer,(byte)0);
            string raw=end>0?Encoding.UTF8.GetString(buffer,0,end):"[]";
            return new {ok=true, discovery_result=result, count=deviceCount, available=available, devices=new JavaScriptSerializer().DeserializeObject(raw)};
        }
        if (op == "connect") {
            if (handles.Count != 0) throw new Exception("Already connected");
            string dir = Path.GetFullPath(Convert.ToString(request["sdk_dir"]));
            if (!File.Exists(Path.Combine(dir,"yxsensor.dll"))) throw new Exception("SDK DLL missing");
            if (!SetDllDirectory(dir)) throw new Exception("Cannot set SDK search directory");
            bool bluetooth = Convert.ToBoolean(request.ContainsKey("bluetooth") && (bool)request["bluetooth"]);
            string[] labels = {"YSC-4201-100-153", "YSC-4201-100-154", "YSC-4201-100-155"};
            ulong[] targets;
            if (bluetooth) {
                targets = FindBluetoothSensors(labels);
            } else {
                object[] ports = (object[])request["ports"];
                if (ports.Length != 3) throw new Exception("需要三个 COM 端口");
                targets = Array.ConvertAll(ports, p => Convert.ToUInt64(p));
                labels = Array.ConvertAll(targets, p => "COM" + p);
            }
            var seen = new HashSet<ulong>();
            var details = new List<object>();
            try {
                for (int i = 0; i < targets.Length; i++) {
                    ulong target = targets[i];
                    if (target == 0 || !seen.Add(target)) throw new Exception("探头地址或端口无效或重复");
                    ulong h = 0;
                    for (int attempt = 0; attempt < (bluetooth ? 3 : 1) && h == 0; attempt++)
                        h = YXSConnect(target);
                    if (h == 0) throw new Exception("无法连接 " + labels[i] + "，请确认 YXLab 已退出");
                    handles.Add(h);
                }
                for (int i = 0; i < handles.Count; i++) {
                    details.Add(InitializeVoltage(handles[i],labels[i]));
                    if (!YXSSetSamplingPeriod(handles[i], 1000000 / SamplingHz))
                        throw new Exception(labels[i] + " 无法设置采样频率");
                    if (!YXSStartReadADContinue(handles[i], 1, 1))
                        throw new Exception(labels[i] + " 无法启动连续采样");
                }
            } catch { CloseAll(); throw; }
            return new {ok=true, devices=labels, sampling_hz=SamplingHz, voltage_range_V=5, device_details=details};
        }
        if (op == "read") {
            if (handles.Count != 3) throw new Exception("Not connected");
            return ReadAfterDrain();
        }
        if (op == "close") { CloseAll(); return new {ok=true}; }
        throw new Exception("Unknown operation");
    }
    static void Main() {
        Console.InputEncoding = new UTF8Encoding(false);
        Console.OutputEncoding = new UTF8Encoding(false);
        var json = new JavaScriptSerializer();
        string line;
        try {
            while ((line=Console.ReadLine()) != null) {
                bool done=false;
                try {
                    var request = json.Deserialize<Dictionary<string,object>>(line);
                    // JavaScriptSerializer decodes arrays to ArrayList in Dictionary values.
                    if (request.ContainsKey("ports") && request["ports"] is System.Collections.ArrayList)
                        request["ports"] = ((System.Collections.ArrayList)request["ports"]).ToArray();
                    object result=Dispatch(request);
                    done = Convert.ToString(request["op"]) == "close";
                    Console.WriteLine(json.Serialize(result));
                } catch (Exception e) { Console.WriteLine(json.Serialize(new {ok=false,error=e.Message})); }
                Console.Out.Flush();
                if(done) break;
            }
        } finally { CloseAll(); }
    }
}
