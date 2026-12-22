"""
RivaTuner Statistics Server (RTSS) Resmi SDK Birebir Entegrasyonu
Guru3D RTSS C++ SDK kaynak kodlarından (RTSSSharedMemorySampleDlg.cpp) doğrudan uyarlanmıştır.
"""
import ctypes
from ctypes import wintypes
import atexit
import os
import sys
import subprocess

FILE_MAP_ALL_ACCESS = 0x000F001F
RTSS_SHARED_MEMORY_NAME = "RTSSSharedMemoryV2"
RTSS_SIGNATURE = 0x52545353  # 'RTSS'

class RTSSOverlay:
    def __init__(self, app_name="WattCost", _watchdog=True):
        self.app_name = app_name
        self._use_watchdog = _watchdog
        self.kernel32 = ctypes.windll.kernel32
        
        self.kernel32.OpenFileMappingW.restype = wintypes.HANDLE
        self.kernel32.OpenFileMappingW.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR]
        
        self.kernel32.MapViewOfFile.restype = wintypes.LPVOID
        self.kernel32.MapViewOfFile.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.DWORD, wintypes.DWORD, ctypes.c_size_t]
        
        self.kernel32.UnmapViewOfFile.argtypes = [wintypes.LPCVOID]
        self.kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        
        # Uygulama beklenmedik kapansa bile OSD'yi temizle
        atexit.register(self.release_osd)
        
        # Windows konsol / oturum kapatma kancası
        try:
            def _console_ctrl_handler(ctrl_type):
                try:
                    self.release_osd()
                except Exception:
                    pass
                return False

            self._handler_ref = ctypes.WINFUNCTYPE(ctypes.c_bool, ctypes.c_ulong)(_console_ctrl_handler)
            self.kernel32.SetConsoleCtrlHandler(self._handler_ref, True)
        except Exception:
            pass

        # Açılışta varsa önceki kalıntıları hemen süpür
        try:
            self.release_osd()
        except Exception:
            pass

        # Sert kapatmaya (Görev Yöneticisi / çökme) karşı gözcü süreç başlat
        if self._use_watchdog:
            self._start_watchdog()

    def _start_watchdog(self):
        """Ana süreç nasıl ölürse ölsün, OSD slotunu temizleyen ayrı bir süreç başlatır."""
        try:
            if getattr(sys, 'frozen', False):
                # Exe modunda çalışırken: kendisini --watch argümanı ile çağır
                args = [sys.executable, "--watch", str(os.getpid()), self.app_name]
            else:
                exe = sys.executable
                pyw = os.path.join(os.path.dirname(exe), "pythonw.exe")
                if os.path.exists(pyw):
                    exe = pyw
                script = os.path.abspath(__file__)
                args = [exe, script, "--watch", str(os.getpid()), self.app_name]
            CREATE_NO_WINDOW = 0x08000000
            DETACHED_PROCESS = 0x00000008
            CREATE_NEW_PROCESS_GROUP = 0x00000200
            CREATE_BREAKAWAY_FROM_JOB = 0x01000000
            base = CREATE_NO_WINDOW | DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
            for flags in (base | CREATE_BREAKAWAY_FROM_JOB, base):
                try:
                    subprocess.Popen(args, creationflags=flags, close_fds=True,
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                    return
                except OSError:
                    continue
        except Exception:
            pass

    def update_osd(self, text):
        """
        RTSS OSD metnini gunceller.
        RTSS_SHARED_MEMORY_OSD_ENTRY yapisi:
          Offset 0   (256 bayt) : szOSD (Goruntulenen metin)
          Offset 256 (256 bayt) : szOSDOwner (Uygulama kimligi, ornegin 'WattCost')
          Offset 512 (4096 bayt): szOSDEx (Genisletilmis metin, v2.7+)
        """
        h_map = self.kernel32.OpenFileMappingW(FILE_MAP_ALL_ACCESS, False, RTSS_SHARED_MEMORY_NAME)
        if not h_map:
            return False
            
        p_buf = self.kernel32.MapViewOfFile(h_map, FILE_MAP_ALL_ACCESS, 0, 0, 0)
        if not p_buf:
            self.kernel32.CloseHandle(h_map)
            return False
            
        b_result = False
        try:
            dw_signature = ctypes.c_uint32.from_address(p_buf).value
            dw_version = ctypes.c_uint32.from_address(p_buf + 4).value
            
            if dw_signature == RTSS_SIGNATURE and dw_version >= 0x00020000:
                dw_osd_entry_size = ctypes.c_uint32.from_address(p_buf + 20).value
                dw_osd_arr_offset = ctypes.c_uint32.from_address(p_buf + 24).value
                dw_osd_arr_size = ctypes.c_uint32.from_address(p_buf + 28).value
                
                # Resmi SDK Mantigi: 
                # 1. Gecis (Pass 0): Once onceden yakaladigimiz slotu ara
                # 2. Gecis (Pass 1): Bulunamazsa ilk bos slotu yakala
                # Not: dw_entry = 1'den baslar (Slot 0 birincil istemciler icindir)
                for dw_pass in range(2):
                    for dw_entry in range(1, dw_osd_arr_size):
                        entry_ptr = p_buf + dw_osd_arr_offset + (dw_entry * dw_osd_entry_size)
                        
                        # szOSDOwner offset 256'dadir!
                        owner_bytes = ctypes.string_at(entry_ptr + 256, 256)
                        owner = owner_bytes.split(b'\x00')[0].decode('latin-1', errors='ignore')
                        
                        if dw_pass == 1:
                            if not owner:
                                owner_raw = self.app_name.encode('latin-1')[:255] + b'\x00'
                                ctypes.memmove(entry_ptr + 256, owner_raw, len(owner_raw))
                                owner = self.app_name
                                
                        if owner == self.app_name:
                            # Metin yoksa veya bossa ekrandan kaldir
                            if not text or not text.strip():
                                ctypes.memset(entry_ptr, 0, dw_osd_entry_size)
                                cur_frame = ctypes.c_uint32.from_address(p_buf + 32).value
                                ctypes.c_uint32.from_address(p_buf + 32).value = cur_frame + 1
                                b_result = True
                                break

                            # Metni Latin-1 ve temiz ASCII olarak hazırla (Unicode bullet • karakterini Latin-1 Middle Dot \xB7 ile eşle)
                            text_sub = text.replace("•", "\xB7").replace("₺", "TL")
                            text_clean = text_sub.encode('latin-1', errors='ignore')
                            
                            # KESIN COZUM: Yazmadan once OSD tamponlarini tamamen SIFIRLA!
                            # Boylece 2 satirdan 1 satira dusuldugunde eski satir artiklari ekranda kalmaz.
                            ctypes.memset(entry_ptr, 0, 256)
                            if dw_version >= 0x00020007:
                                ctypes.memset(entry_ptr + 512, 0, 4096)

                            # Resmi SDK Kuralı: v2.7+ ise YALNIZCA szOSDEx alanına yazılır.
                            # Hem szOSD hem szOSDEx'e yazılırsa RTSS ekranda çift (duplicate) metin çizer!
                            if dw_version >= 0x00020007:
                                osd_long = text_clean[:4095] + b'\x00'
                                ctypes.memmove(entry_ptr + 512, osd_long, len(osd_long))
                            else:
                                osd_short = text_clean[:255] + b'\x00'
                                ctypes.memmove(entry_ptr, osd_short, len(osd_short))
                                
                            # RESMI SDK: pMem->dwOSDFrame++ (offset 32)
                            cur_frame = ctypes.c_uint32.from_address(p_buf + 32).value
                            ctypes.c_uint32.from_address(p_buf + 32).value = cur_frame + 1
                            
                            b_result = True
                            break
                            
                    if b_result:
                        break
        finally:
            self.kernel32.UnmapViewOfFile(p_buf)
            self.kernel32.CloseHandle(h_map)
            
        return b_result

    def release_osd(self):
        """Uygulama kapanirken OSD slotunu tamamen temizler ve ekrandan kaldirir."""
        h_map = self.kernel32.OpenFileMappingW(FILE_MAP_ALL_ACCESS, False, RTSS_SHARED_MEMORY_NAME)
        if not h_map:
            return
        p_buf = self.kernel32.MapViewOfFile(h_map, FILE_MAP_ALL_ACCESS, 0, 0, 0)
        if not p_buf:
            self.kernel32.CloseHandle(h_map)
            return
        try:
            dw_signature = ctypes.c_uint32.from_address(p_buf).value
            if dw_signature == RTSS_SIGNATURE:
                dw_osd_entry_size = ctypes.c_uint32.from_address(p_buf + 20).value
                dw_osd_arr_offset = ctypes.c_uint32.from_address(p_buf + 24).value
                dw_osd_arr_size = ctypes.c_uint32.from_address(p_buf + 28).value
                
                cleared = False
                for dw_entry in range(dw_osd_arr_size):
                    entry_ptr = p_buf + dw_osd_arr_offset + (dw_entry * dw_osd_entry_size)
                    owner = ctypes.string_at(entry_ptr + 256, 256).split(b'\x00')[0].decode('latin-1', errors='ignore')
                    osd = ctypes.string_at(entry_ptr, 256).split(b'\x00')[0].decode('latin-1', errors='ignore')
                    osd_ex = ctypes.string_at(entry_ptr + 512, 512).split(b'\x00')[0].decode('latin-1', errors='ignore')
                    
                    if (owner == self.app_name or self.app_name in osd or self.app_name in osd_ex or
                        ("TL/sa" in osd) or ("TL" in osd and "W" in osd) or
                        ("TL/sa" in osd_ex) or ("TL" in osd_ex and "W" in osd_ex)):
                        ctypes.memset(entry_ptr, 0, dw_osd_entry_size)
                        cleared = True
                        
                if cleared:
                    cur_frame = ctypes.c_uint32.from_address(p_buf + 32).value
                    ctypes.c_uint32.from_address(p_buf + 32).value = cur_frame + 1
        finally:
            self.kernel32.UnmapViewOfFile(p_buf)
            self.kernel32.CloseHandle(h_map)

    def get_active_fps(self):
        """RTSS arrApp dizisinden aktif 3D oyunun anlık FPS değerini okur."""
        h_map = self.kernel32.OpenFileMappingW(FILE_MAP_ALL_ACCESS, False, RTSS_SHARED_MEMORY_NAME)
        if not h_map:
            return 0.0
        p_buf = self.kernel32.MapViewOfFile(h_map, FILE_MAP_ALL_ACCESS, 0, 0, 0)
        if not p_buf:
            self.kernel32.CloseHandle(h_map)
            return 0.0
        active_fps = 0.0
        try:
            dw_signature = ctypes.c_uint32.from_address(p_buf).value
            dw_version = ctypes.c_uint32.from_address(p_buf + 4).value
            if dw_signature == RTSS_SIGNATURE and dw_version >= 0x00020000:
                app_size = ctypes.c_uint32.from_address(p_buf + 8).value
                app_offset = ctypes.c_uint32.from_address(p_buf + 12).value
                app_count = ctypes.c_uint32.from_address(p_buf + 16).value
                for i in range(app_count):
                    ptr = p_buf + app_offset + i * app_size
                    pid = ctypes.c_uint32.from_address(ptr).value
                    if pid:
                        name = ctypes.string_at(ptr + 4, 260).split(b'\x00')[0].decode('latin-1', errors='ignore').lower()
                        if "rtss.exe" in name:
                            continue
                        t0 = ctypes.c_uint32.from_address(ptr + 268).value
                        t1 = ctypes.c_uint32.from_address(ptr + 272).value
                        frames = ctypes.c_uint32.from_address(ptr + 276).value
                        if t1 > t0:
                            fps = 1000.0 * frames / (t1 - t0)
                            if fps > active_fps:
                                active_fps = fps
        finally:
            self.kernel32.UnmapViewOfFile(p_buf)
            self.kernel32.CloseHandle(h_map)
        return active_fps



_NOISE_EXES = frozenset({
    "applicationframehost.exe",
    "textinputhost.exe",
    "shellexperiencehost.exe",
    "searchhost.exe",
    "startmenuexperiencehost.exe",
    "systemsettings.exe",
    "lockapp.exe",
})


def _get_exe_path_for_pid(pid: int) -> str:
    """Verilen Windows PID için tam çalıştırılabilir dosya yolunu döner."""
    if not pid:
        return ""
    k32 = ctypes.windll.kernel32
    PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    h_proc = k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, int(pid))
    if not h_proc:
        return ""
    try:
        buf_len = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        if k32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(buf_len)):
            return buf.value
    except Exception:
        pass
    finally:
        k32.CloseHandle(h_proc)
    return ""


def _get_exe_name_for_pid(pid: int) -> str:
    """Verilen Windows PID için çalıştırılabilir dosya adını (küçük harf) döner."""
    path = _get_exe_path_for_pid(pid)
    return os.path.basename(path).lower() if path else ""


def _resolve_uwp_child_exe(hwnd, parent_pid: int) -> str:
    """ApplicationFrameHost.exe (UWP/Store) pencerelerinde gerçek alt süreç .exe adını bulur."""
    found = [""]
    try:
        u32 = ctypes.windll.user32

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _child_cb(child_hwnd, _lparam):
            try:
                cpid = wintypes.DWORD(0)
                u32.GetWindowThreadProcessId(child_hwnd, ctypes.byref(cpid))
                if cpid.value and cpid.value != parent_pid:
                    exe = _get_exe_name_for_pid(cpid.value)
                    if exe and exe != "applicationframehost.exe":
                        found[0] = exe
                        return False
            except Exception:
                pass
            return True

        u32.EnumChildWindows(hwnd, _child_cb, 0)
    except Exception:
        pass
    return found[0]


def get_foreground_exe_name() -> str:
    """O an önde olan (aktif) pencerenin .exe adını döner; UWP uygulamaları dahil."""
    try:
        u32 = ctypes.windll.user32
        hwnd = u32.GetForegroundWindow()
        if not hwnd:
            return ""
        pid = wintypes.DWORD(0)
        u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        exe = _get_exe_name_for_pid(pid.value)
        if exe == "applicationframehost.exe":
            real_exe = _resolve_uwp_child_exe(hwnd, pid.value)
            if real_exe:
                return real_exe
        return exe
    except Exception:
        return ""


def list_running_window_apps() -> list[tuple[str, str, str]]:
    """Açık ve görünür pencerelerin (exe_adı, pencere_başlığı, tam_yol) listesini döner."""
    results: dict[str, tuple[str, str]] = {}
    try:
        u32 = ctypes.windll.user32
        own_pid = os.getpid()

        @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        def _enum_cb(hwnd, _lparam):
            try:
                if not u32.IsWindowVisible(hwnd):
                    return True
                length = u32.GetWindowTextLengthW(hwnd)
                if length <= 0:
                    return True
                pid = wintypes.DWORD(0)
                u32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
                if not pid.value or pid.value == own_pid:
                    return True
                full_path = _get_exe_path_for_pid(pid.value)
                exe = os.path.basename(full_path).lower() if full_path else ""
                if exe == "applicationframehost.exe":
                    real_exe = _resolve_uwp_child_exe(hwnd, pid.value)
                    if real_exe:
                        exe = real_exe
                if not exe or exe in _NOISE_EXES:
                    return True
                if exe not in results:
                    tbuf = ctypes.create_unicode_buffer(length + 1)
                    u32.GetWindowTextW(hwnd, tbuf, length + 1)
                    title = tbuf.value.strip()
                    if title:
                        results[exe] = (title, full_path)
            except Exception:
                pass
            return True

        u32.EnumWindows(_enum_cb, 0)
    except Exception:
        pass
    return sorted(((exe, v[0], v[1]) for exe, v in results.items()), key=lambda item: item[0])


def list_running_window_exes() -> list[tuple[str, str]]:
    """Açık ve görünür pencerelerin (exe_adı, pencere_başlığı) listesini döner."""
    return [(exe, title) for exe, title, _path in list_running_window_apps()]


class _PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [
        ("dwSize", wintypes.DWORD),
        ("cntUsage", wintypes.DWORD),
        ("th32ProcessID", wintypes.DWORD),
        ("th32DefaultHeapID", ctypes.c_size_t),
        ("th32ModuleID", wintypes.DWORD),
        ("cntThreads", wintypes.DWORD),
        ("th32ParentProcessID", wintypes.DWORD),
        ("pcPriClassBase", ctypes.c_long),
        ("dwFlags", wintypes.DWORD),
        ("szExeFile", wintypes.WCHAR * 260),
    ]


def get_running_exe_names() -> set[str]:
    """O an çalışan tüm işlemlerin küçük harfli .exe adlarını tek bir hızlı snapshot ile döner."""
    names: set[str] = set()
    TH32CS_SNAPPROCESS = 0x00000002
    k32 = ctypes.windll.kernel32
    k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    k32.CreateToolhelp32Snapshot.argtypes = [wintypes.DWORD, wintypes.DWORD]
    h_snap = k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not h_snap or h_snap == ctypes.c_void_p(-1).value:
        return names
    try:
        pe = _PROCESSENTRY32W()
        pe.dwSize = ctypes.sizeof(_PROCESSENTRY32W)
        if k32.Process32FirstW(h_snap, ctypes.byref(pe)):
            while True:
                exe = str(pe.szExeFile or "").strip().lower()
                if exe:
                    names.add(exe)
                if not k32.Process32NextW(h_snap, ctypes.byref(pe)):
                    break
    except Exception:
        pass
    finally:
        k32.CloseHandle(h_snap)
    return names


def is_exe_running(exe_name: str) -> bool:
    """Belirtilen .exe adının arka planda hâlâ çalışıp çalışmadığını kontrol eder."""
    target = os.path.basename(str(exe_name or "").strip()).lower()
    if not target:
        return False
    return target in get_running_exe_names()


def extract_exe_icon_pil(path: str, size: int = 20):
    """Bir .exe dosyasının simgesini PIL.Image (RGBA) olarak çıkarır; başarısızsa None döner."""
    if not path or not os.path.isfile(path):
        return None
    try:
        import win32gui
        import win32ui
        import win32con
        from PIL import Image
    except Exception:
        return None

    large, small = None, None
    hicon = None
    hdc = None
    hbmp = None
    try:
        large, small = win32gui.ExtractIconEx(path, 0)
        hicon = (large[0] if large else None) or (small[0] if small else None)
        if not hicon:
            return None

        ico_x = 32
        ico_y = 32
        screen_dc = win32gui.GetDC(0)
        try:
            dc = win32ui.CreateDCFromHandle(screen_dc)
            hdc = dc.CreateCompatibleDC()
            hbmp = win32ui.CreateBitmap()
            hbmp.CreateCompatibleBitmap(dc, ico_x, ico_y)
            hdc.SelectObject(hbmp)
            # Şeffaf arka plan temizliği (alpha kanalını korumak için 32-bit DrawIconEx)
            hdc.DrawIcon((0, 0), hicon)
            bmpinfo = hbmp.GetInfo()
            bmpstr = hbmp.GetBitmapBits(True)
            img = Image.frombuffer(
                "RGBA",
                (bmpinfo["bmWidth"], bmpinfo["bmHeight"]),
                bmpstr,
                "raw",
                "BGRA",
                0,
                1,
            )
            # Alpha tamamen 0 geldiyse RGB + non-black maskesi uygula
            alpha_ext = img.getchannel("A").getextrema()
            if alpha_ext == (0, 0):
                img = img.convert("RGB").convert("RGBA")
            if img.size != (size, size):
                img = img.resize((size, size), Image.LANCZOS)
            return img
        finally:
            if hdc is not None:
                try:
                    hdc.DeleteDC()
                except Exception:
                    pass
            win32gui.ReleaseDC(0, screen_dc)
    except Exception:
        return None
    finally:
        for grp in (large, small):
            if grp:
                for ic in grp:
                    try:
                        win32gui.DestroyIcon(ic)
                    except Exception:
                        pass


def _watch_and_clear(pid, app_name):
    """Verilen PID kapanana kadar bekler, sonra OSD slotunu temizler."""
    k32 = ctypes.windll.kernel32
    k32.OpenProcess.restype = wintypes.HANDLE
    k32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    k32.CloseHandle.argtypes = [wintypes.HANDLE]
    SYNCHRONIZE = 0x00100000
    h = k32.OpenProcess(SYNCHRONIZE, False, int(pid))
    if h:
        k32.WaitForSingleObject(h, 0xFFFFFFFF)  # INFINITE
        k32.CloseHandle(h)
    # Süreç yok / kapandı: temizle
    RTSSOverlay(app_name, _watchdog=False).release_osd()


if __name__ == "__main__":
    if len(sys.argv) >= 3 and sys.argv[1] == "--watch":
        _watch_and_clear(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else "WattCost")
    else:
        overlay = RTSSOverlay()
        print("Resmi SDK protokolü ile OSD test ediliyor...")
        text = "WattCost: 161 W | 0.42 TL/sa\nOturum: 1.25 TL"
        success = overlay.update_osd(text)
        print("Guncelleme Sonucu:", success)
