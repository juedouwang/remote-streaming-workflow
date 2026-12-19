<#
.SYNOPSIS
    Host-side Virtual Microphone setup helper for StreamSync v3.0:
      1. Requires VB-Audio Virtual Cable (download official driver from https://vb-audio.com/Cable/).
      2. Sets "CABLE Output" as Windows default Recording/Capture device.
      3. Restores pre-existing default Render/Speaker device (e.g. "Steam Streaming Speakers") so
         VB-CABLE does NOT hijack Moonlight playback or create mic echo.
      4. Opens Windows Firewall inbound UDP 51822 strictly for virtual LAN subnets.
#>
param(
    [string]$VbCableDir = "C:\Tools\VBCABLE",
    [string]$FallbackSpeakerMatch = "Steam Streaming Speakers",
    [int]$MicPort = 51822,
    [string]$WgSubnet = "10.126.127.0/24",
    [string]$EtSubnet = "10.126.126.0/24"
)

$isAdmin = ([Security.Principal.WindowsPrincipal][Security.Principal.WindowsIdentity]::GetCurrent()).IsInRole([Security.Principal.WindowsBuiltInRole]::Administrator)
if (-not $isAdmin) {
    $argStr = "-NoProfile -ExecutionPolicy Bypass -File `"$PSCommandPath`" -VbCableDir `"$VbCableDir`" -FallbackSpeakerMatch `"$FallbackSpeakerMatch`" -MicPort $MicPort"
    Start-Process powershell.exe -Verb RunAs -ArgumentList $argStr
    exit 0
}

$cs = @'
using System;
using System.Runtime.InteropServices;

public static class CoreAudioHelper {
    [ComImport, Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]
    private class MMDeviceEnumeratorCom {}

    [ComImport, Guid("870AF99C-171D-4F9E-AF0D-E63DF40C2BC9")]
    private class PolicyConfigClientCom {}

    [Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceEnumerator {
        int EnumAudioEndpoints(int dataFlow, int stateMask, out IMMDeviceCollection devices);
        int GetDefaultAudioEndpoint(int dataFlow, int role, out IMMDevice endpoint);
    }

    [Guid("0BD7A1BE-7A1A-44DB-8397-CC5392387B5E"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDeviceCollection {
        int GetCount(out uint count);
        int Item(uint index, out IMMDevice device);
    }

    [Guid("D666063F-1587-4E43-81F1-B948E807363F"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IMMDevice {
        int Activate(ref Guid iid, int clsCtx, IntPtr activationParams, [MarshalAs(UnmanagedType.IUnknown)] out object iface);
        int OpenPropertyStore(int access, out IPropertyStore props);
        int GetId([MarshalAs(UnmanagedType.LPWStr)] out string id);
    }

    [StructLayout(LayoutKind.Sequential)]
    private struct PROPERTYKEY { public Guid fmtid; public uint pid; }

    [StructLayout(LayoutKind.Explicit)]
    private struct PROPVARIANT {
        [FieldOffset(0)] public ushort vt;
        [FieldOffset(8)] public IntPtr p;
    }

    [Guid("886D8EEB-8CF2-4446-8D02-CDBA1DBDCF99"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPropertyStore {
        int GetCount(out uint count);
        int GetAt(uint i, out PROPERTYKEY key);
        int GetValue(ref PROPERTYKEY key, out PROPVARIANT val);
    }

    [Guid("F8679F50-850A-41CF-9C72-430F290290C8"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
    private interface IPolicyConfig {
        int GetMixFormat(string id, IntPtr fmt);
        int GetDeviceFormat(string id, int def, IntPtr fmt);
        int ResetDeviceFormat(string id);
        int SetDeviceFormat(string id, IntPtr epFmt, IntPtr mixFmt);
        int GetProcessingPeriod(string id, int def, IntPtr defP, IntPtr minP);
        int SetProcessingPeriod(string id, IntPtr p);
        int GetShareMode(string id, IntPtr mode);
        int SetShareMode(string id, IntPtr mode);
        int GetPropertyValue(string id, IntPtr key, IntPtr val);
        int SetPropertyValue(string id, IntPtr key, IntPtr val);
        int SetDefaultEndpoint([MarshalAs(UnmanagedType.LPWStr)] string id, int role);
        int SetEndpointVisibility([MarshalAs(UnmanagedType.LPWStr)] string id, int visible);
    }

    private static string GetName(IMMDevice dev) {
        IPropertyStore store;
        dev.OpenPropertyStore(0, out store);
        var key = new PROPERTYKEY { fmtid = new Guid("A45C254E-DF1C-4EFD-8020-67D146A850E0"), pid = 14 };
        PROPVARIANT v;
        store.GetValue(ref key, out v);
        return v.vt == 31 ? Marshal.PtrToStringUni(v.p) : "";
    }

    public static string GetDefaultId(int dataFlow) {
        try {
            var en = (IMMDeviceEnumerator)new MMDeviceEnumeratorCom();
            IMMDevice d;
            if (en.GetDefaultAudioEndpoint(dataFlow, 0, out d) == 0 && d != null) {
                string id; d.GetId(out id);
                return id ?? "";
            }
        } catch {}
        return "";
    }

    public static string GetDefaultName(int dataFlow) {
        try {
            var en = (IMMDeviceEnumerator)new MMDeviceEnumeratorCom();
            IMMDevice d;
            if (en.GetDefaultAudioEndpoint(dataFlow, 0, out d) == 0 && d != null) {
                return GetName(d);
            }
        } catch {}
        return "";
    }

    public static bool HasEndpointMatch(int dataFlow, string substr) {
        var en = (IMMDeviceEnumerator)new MMDeviceEnumeratorCom();
        IMMDeviceCollection col;
        en.EnumAudioEndpoints(dataFlow, 1, out col);
        uint n; col.GetCount(out n);
        for (uint i = 0; i < n; i++) {
            IMMDevice d; col.Item(i, out d);
            string name = GetName(d);
            if (name != null && name.IndexOf(substr, StringComparison.OrdinalIgnoreCase) >= 0) return true;
        }
        return false;
    }

    public static void ListAll() {
        var en = (IMMDeviceEnumerator)new MMDeviceEnumeratorCom();
        string[] flows = { "Render", "Capture" };
        for (int f = 0; f < 2; f++) {
            string defId = GetDefaultId(f);
            IMMDeviceCollection col;
            en.EnumAudioEndpoints(f, 1, out col);
            uint n; col.GetCount(out n);
            Console.WriteLine("== " + flows[f] + " (" + n + ") ==");
            for (uint i = 0; i < n; i++) {
                IMMDevice d; col.Item(i, out d);
                string id; d.GetId(out id);
                Console.WriteLine((id == defId ? "  [DEFAULT] " : "            ") + GetName(d) + " | " + id);
            }
        }
    }

    public static bool SetDefaultById(string id) {
        if (string.IsNullOrEmpty(id)) return false;
        var pc = (IPolicyConfig)new PolicyConfigClientCom();
        pc.SetDefaultEndpoint(id, 0);
        pc.SetDefaultEndpoint(id, 1);
        pc.SetDefaultEndpoint(id, 2);
        return true;
    }

    public static bool SetDefaultByMatch(int dataFlow, string substr) {
        var en = (IMMDeviceEnumerator)new MMDeviceEnumeratorCom();
        IMMDeviceCollection col;
        en.EnumAudioEndpoints(dataFlow, 1, out col);
        uint n; col.GetCount(out n);
        for (uint i = 0; i < n; i++) {
            IMMDevice d; col.Item(i, out d);
            string name = GetName(d);
            if (name != null && name.IndexOf(substr, StringComparison.OrdinalIgnoreCase) >= 0) {
                string id; d.GetId(out id);
                SetDefaultById(id);
                Console.WriteLine("Set default flow=" + dataFlow + " -> " + name);
                return true;
            }
        }
        return false;
    }
}
'@
Add-Type -TypeDefinition $cs

$preRenderId = [CoreAudioHelper]::GetDefaultId(0)
$preRenderName = [CoreAudioHelper]::GetDefaultName(0)

if (-not [CoreAudioHelper]::HasEndpointMatch(1, "CABLE Output")) {
    $vbExe = Join-Path $VbCableDir "VBCABLE_Setup_x64.exe"
    if (-not (Test-Path $vbExe)) {
        throw "VBCABLE_Setup_x64.exe not found in $VbCableDir. Download official VB-CABLE from https://vb-audio.com/Cable/ first."
    }
    Start-Process -FilePath $vbExe -ArgumentList "-i", "-h" -WorkingDirectory $VbCableDir -Wait
    Start-Sleep -Seconds 3
}

# Lower VB-CABLE internal latency from default 7168 (~149ms) to 2048 (~42ms) and refresh MEDIA device
$vbReg = "HKLM:\SOFTWARE\VB-Audio\Cable"
if (Test-Path $vbReg) {
    Set-ItemProperty -Path $vbReg -Name "VBAudioCableWDM_Latency" -Type DWord -Value 2048
    Get-PnpDevice -Class MEDIA -ErrorAction SilentlyContinue |
        Where-Object { $_.FriendlyName -like '*VB-Audio Virtual Cable*' } |
        ForEach-Object {
            Disable-PnpDevice -InstanceId $_.InstanceId -Confirm:$false -ErrorAction SilentlyContinue
            Start-Sleep -Seconds 1
            Enable-PnpDevice -InstanceId $_.InstanceId -Confirm:$false -ErrorAction SilentlyContinue
        }
    Start-Sleep -Seconds 2
}

for ($retry = 0; $retry -lt 5; $retry++) {
    if ([CoreAudioHelper]::SetDefaultByMatch(1, "CABLE Output")) { break }
    Start-Sleep -Seconds 1
}

$curRenderName = [CoreAudioHelper]::GetDefaultName(0)
if ($curRenderName -match "CABLE|VB-Audio" -or -not $curRenderName) {
    if ($preRenderId -and $preRenderName -notmatch "CABLE") {
        [CoreAudioHelper]::SetDefaultById($preRenderId) | Out-Null
    } else {
        [CoreAudioHelper]::SetDefaultByMatch(0, $FallbackSpeakerMatch) | Out-Null
    }
}

$ruleName = "StreamSync-Mic-UDP-$MicPort"
Remove-NetFirewallRule -DisplayName $ruleName -ErrorAction SilentlyContinue
New-NetFirewallRule -DisplayName $ruleName `
    -Direction Inbound -Action Allow -Protocol UDP -LocalPort $MicPort `
    -RemoteAddress @($WgSubnet, $EtSubnet) -Profile Any | Out-Null

[CoreAudioHelper]::ListAll()
