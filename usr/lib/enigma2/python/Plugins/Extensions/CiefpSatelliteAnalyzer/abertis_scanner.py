# abertis_scanner.py
from enigma import eTimer, eServiceReference, eDVBDB, eConsoleAppContainer
from Screens.Screen import Screen
from Components.ActionMap import ActionMap
from Components.Label import Label
from Components.Button import Button
from Components.ProgressBar import ProgressBar
from Components.ScrollLabel import ScrollLabel
from Components.MenuList import MenuList
from Screens.MessageBox import MessageBox
from Components.Pixmap import Pixmap
import json, os, re, time

PLUGIN_PATH = "/usr/lib/enigma2/python/Plugins/Extensions/CiefpSatelliteAnalyzer"


class AutoAbertisScanScreen(Screen):
    skin = """
    <screen name="AutoAbertisScanScreen" position="center,center" size="1920,1080" title="..:: Auto Abertis Scanner ::..">
        <!-- Pozadina levo -->
        <eLabel position="0,0" size="1520,1080" backgroundColor="#0D1B36" zPosition="-1" />
        <!-- Pozadina desno -->
        <eLabel position="1520,500" size="400,580" backgroundColor="#0D1B36" zPosition="-1" />
        <!-- Slika desno gore -->
        <widget name="background2" pixmap="/usr/lib/enigma2/python/Plugins/Extensions/CiefpSatelliteAnalyzer/analyzer3.png" position="1520,0" size="400,500" />

        <!-- Lista PID-ova -->
        <widget name="list" position="20,20" size="1480,340"
                foregroundColor="#ffffff" backgroundColor="#1a1a1a" font="Console;26" />

        <!-- Status -->
        <widget name="status" position="20,370" size="1480,40" font="Regular;24"
                foregroundColor="yellow" transparent="1" halign="left" valign="center" />

        <!-- Progress bar -->
        <widget name="progress" position="20,415" size="1480,30" />

        <!-- Log (povećano na ~520px visine / ~22 linije) -->
        <widget name="log" position="20,455" size="1480,605" font="Console;18"
                foregroundColor="#BBBBBB" backgroundColor="#0a1428" />

        <!-- Naslov desno -->
        <widget source="Title" render="Label" position="1520,520" size="400,50"
                font="Regular;28" halign="center" valign="center" foregroundColor="white" backgroundColor="#0D1B36" />

        <!-- Dugmad desno -->
        <widget name="key_red" position="1560,600" size="320,44" backgroundColor="red"
                font="Bold;22" foregroundColor="#000000" halign="center" valign="center" />
        <widget name="key_green" position="1560,660" size="320,44" backgroundColor="green"
                font="Bold;22" foregroundColor="#000000" halign="center" valign="center" />
        <widget name="key_yellow" position="1560,720" size="320,44" backgroundColor="yellow"
                font="Bold;22" foregroundColor="#000000" halign="center" valign="center" />
        <widget name="key_blue" position="1560,780" size="320,44" backgroundColor="blue"
                font="Bold;22" foregroundColor="#000000" halign="center" valign="center" />
    </screen>
    """

    def __init__(self, session, parent=None):
        Screen.__init__(self, session)
        self.parent = parent
        self.scan_results = []
        self.current_idx = 0
        self.queue = []
        self.scanning = False
        self.log_lines = []
        # Brojači za status
        self.ok_count = 0
        self.fail_count = 0
        self.scan_start_time = 0
        self.status_timer = eTimer()
        self.status_timer.callback.append(self.updateStatusLine)

        # Container za astra --analyze
        self.analyze_container = None
        self.analyze_buffer = []

        # Polling parametri za analyze
        self.analyze_elapsed_ms = 0
        self.analyze_step_ms = 1000     # provera svake sekunde
        self.analyze_max_ms = 120000    # max 120s po PID-u
        self.early_exit_ms = 6000       # rani izlaz ako su imena popunjena

        self["list"] = MenuList([])
        self["status"] = Label("Ready")
        self["progress"] = ProgressBar()
        self["log"] = ScrollLabel("")
        self["background2"] = Pixmap()  # placeholder za pixmap
        self["key_red"] = Button("Close")
        self["key_green"] = Button("Start Scan")
        self["key_yellow"] = Button("Stop Scan")
        self["key_blue"] = Button("Save Log")

        self["actions"] = ActionMap(["OkCancelActions", "ColorActions", "DirectionActions"],
                                    {
                                        "cancel": self.keyClose,
                                        "red": self.keyClose,
                                        "green": self.keyStart,
                                        "yellow": self.keyStop,
                                        "blue": self.keySaveLog,
                                        "up": self["list"].up,
                                        "down": self["list"].down,
                                    }, -2)

        # Tajmeri
        self.lock_timer = eTimer()
        self.lock_timer.callback.append(self.onLockWaitDone)

        self.probe_timer = eTimer()
        self.probe_timer.callback.append(self.onProbeWaitDone)

        self.analyze_timer = eTimer()
        self.analyze_timer.callback.append(self.onAnalyzeTimeout)

        self.onLayoutFinish.append(self.loadDb)

    # -------------------- učitavanje baze --------------------
    def loadDb(self):
        txt_path = os.path.join(PLUGIN_PATH, "astraslonikmod.txt")
        print("[AutoAbertisScan] loadDb called, path:", txt_path)
        if not os.path.exists(txt_path):
            print("[AutoAbertisScan] NOT FOUND:", txt_path)
            self["status"].setText("File not found: astraslonikmod.txt")
            return
        print("[AutoAbertisScan] size:", os.path.getsize(txt_path))
        self.queue = parse_astra_txt(txt_path)
        print("[AutoAbertisScan] parsed:", len(self.queue))
        self.log(f"Loaded {len(self.queue)} PIDs from {os.path.basename(txt_path)}")

        items = []
        pids = [str(q["pid"]) for q in self.queue]
        cols = 6  # broj kolona (PID-ova po redu)
        for i in range(0, len(pids), cols):
            row = pids[i:i + cols]
            items.append("  ".join(f"PID {p:>5}" for p in row))
        self["list"].setList(items)
        self["list"].setList(items)
        self["progress"].setValue(0)
        self["status"].setText(f"Loaded {len(self.queue)} PIDs")

    # -------------------- log --------------------
    def log(self, msg):
        ts = time.strftime("%H:%M:%S")
        line = f"[{ts}] {msg}"
        print(f"[AutoAbertisScan] {line}")
        self.log_lines.append(line)
        # Prikaži poslednjih 20 linija umesto 6
        self["log"].setText("\n".join(self.log_lines[-26:]))

    def keySaveLog(self):
        path = f"/tmp/abertis_scan_{time.strftime('%Y%m%d_%H%M%S')}.log"
        with open(path, "w") as f:
            f.write("\n".join(self.log_lines))
        self.session.open(MessageBox, f"Log saved:\n{path}", MessageBox.TYPE_INFO, timeout=4)

    # -------------------- kontrola skeniranja --------------------
    def keyStart(self):
        if self.scanning:
            self.log("Scan already running")
            return
        if not self.queue:
            self.log("Queue is empty")
            return

        self.scanning = True
        self.current_idx = 0
        self.scan_results = []
        self.ok_count = 0
        self.fail_count = 0
        self.scan_start_time = time.time()
        self["progress"].setValue(0)
        self.log("=== Starting auto scan ===")

        # Pokreni štopericu koja osvežava status svake sekunde
        self.status_timer.start(1000)
        try:
            os.system("systemctl restart astra-sm")
            self.log("astra-sm restarted")
            time.sleep(2)
        except Exception as e:
            self.log(f"astra-sm restart error: {e}")

        self.startNextPid()

    def keyStop(self):
        if not self.scanning:
            self.log("Scan not running")
            return
        self.log("=== Stopping scan (user request) ===")
        self.status_timer.stop()
        self._abortCurrent()
        self.scanning = False
        self["status"].setText("Scan stopped by user")

    def _abortCurrent(self):
        # Zaustavi sve tajmere
        try:
            self.lock_timer.stop()
            self.probe_timer.stop()
            self.analyze_timer.stop()
        except Exception:
            pass
        # Ubij analyze container ako radi
        if self.analyze_container:
            try:
                self.analyze_container.kill()
            except Exception:
                pass
            self.analyze_container = None

    def startNextPid(self):
        if not self.scanning:
            return
        if self.current_idx >= len(self.queue):
            self.finishScan()
            return

        item = self.queue[self.current_idx]
        self["status"].setText(f"PID {item['pid']} ({self.current_idx + 1}/{len(self.queue)})")
        self.log(f"Switching to carrier: {item['purtator_ref']}")

        # 1. Prebaci tuner na nosivi kanal
        try:
            ref = eServiceReference(item["purtator_ref"])
            self.session.nav.playService(ref)
        except Exception as e:
            self.log(f"playService error: {e}")
            self.nextAfterError()
            return

        # 2. Sačekaj da se tuner zaključa (2.5s)
        self.lock_timer.start(4000, True)

    def onLockWaitDone(self):
        if not self.scanning:
            return
        item = self.queue[self.current_idx]
        self.log(f"Tuner locked, probing PID {item['pid']} via {item['channel_url']}")
        self.probe_pid(item)

    def probe_pid(self, item):
        """Pokreni astra --analyze asinhrono preko eConsoleAppContainer"""
        url = item["channel_url"]
        self.analyze_buffer = []
        self.analyze_container = eConsoleAppContainer()

        cmd = f'astra --analyze "{url}"'
        self.analyze_container.dataAvail.append(self.onAnalyzeData)
        self.analyze_container.appClosed.append(self.onAnalyzeClosed)

        self.log(f"PID {item['pid']}: starting analyze")
        try:
            self.analyze_container.execute(cmd)
        except Exception as e:
            self.log(f"PID {item['pid']}: execute error: {e}")
            self.nextAfterError()
            return
        # Periodična provera svake sekunde (ne single-shot!)
        self.analyze_elapsed_ms = 0
        self.analyze_timer.start(self.analyze_step_ms, False)

    def onAnalyzeData(self, data):
        try:
            text = data.decode("utf-8", errors="ignore")
            self.analyze_buffer.append(text)
        except Exception as e:
            print(f"[AutoAbertisScan] onAnalyzeData error: {e}")

    def onAnalyzeTimeout(self):
        if not self.analyze_container:
            return
        self.analyze_elapsed_ms += self.analyze_step_ms

        full_output = "".join(self.analyze_buffer)
        programs = parse_astra_analyze_output(full_output)
        bitrate_lines = full_output.count("INFO: Bitrate:")
        has_sdt = "SDT:" in full_output
        sdt_complete = "SDT: crc32:" in full_output

        all_named = True
        if programs:
            for p in programs:
                nm = (p.get("name") or "").strip()
                if not nm or nm.startswith("SID "):
                    all_named = False
                    break
        else:
            all_named = False

        early_exit = False
        # 1) Prekini tek kada je SDT kompletiran (stigao SDT: crc32:)
        if has_sdt and sdt_complete and programs:
            early_exit = True

        # 2) Ako ima 5 Bitrate linija -> prekini (brzi tok) — samo ako nema SDT-a
        if bitrate_lines >= 5 and not has_sdt:
            early_exit = True

        # 3) Safety net: max vreme
        if self.analyze_elapsed_ms >= self.analyze_max_ms:
            early_exit = True

        item = self.queue[self.current_idx]
        self.log(
            f"DEBUG PID {item['pid']}: elapsed={self.analyze_elapsed_ms}, "
            f"bitrate={bitrate_lines}, programs={len(programs)}, "
            f"has_sdt={has_sdt}, all_named={all_named}, early_exit={early_exit}"
        )

        if early_exit:
            try:
                self.analyze_container.kill()
            except Exception:
                pass
            self.analyze_container = None

            # Sačuvaj sirovi log za svaki PID
            raw_dir = "/tmp/abertis_scan_raw"
            os.makedirs(raw_dir, exist_ok=True)
            try:
                with open(os.path.join(raw_dir, f"pid{item['pid']}.log"), "w") as f:
                    f.write(full_output)
            except Exception as e:
                print(f"[AutoAbertisScan] raw log write error: {e}")

            # VAŽNO: parsiraj ponovo ceo full_output (ne samo programs iz ovog poziva)
            programs = parse_astra_analyze_output(full_output)
            self.log(
                f"PID {item['pid']}: analyze finished ({self.analyze_elapsed_ms} ms), "
                f"bitrate_lines={bitrate_lines}, out={len(full_output)}, "
                f"programs={len(programs)}, all_named={all_named}"
            )

            if programs:
                self.ok_count += 1
            else:
                self.fail_count += 1

            for p in programs:
                self.scan_results.append({
                    "source_pid": item["pid"],
                    "purtator_ref": item["purtator_ref"],
                    "program_id": p["sid"],
                    "name": p.get("name", ""),
                    "provider": p.get("provider", ""),
                    "type": p.get("type", "TV"),
                    "tsid": p.get("tsid"),
                    "onid": p.get("onid"),
                    "streams": p.get("streams", []),
                    "channel_url": item["channel_url"],
                })

            if not self.scanning:
                return

            self.current_idx += 1
            pct = int(100 * self.current_idx / len(self.queue))
            self["progress"].setValue(pct)
            self.probe_timer.start(500, True)
            return

        self.analyze_timer.start(self.analyze_step_ms, False)

    def updateStatusLine(self):
        if not self.scanning:
            return
        if self.queue:
            idx = min(self.current_idx, len(self.queue) - 1)
            current_pid = self.queue[idx]["pid"]
            total = len(self.queue)
            elapsed = int(time.time() - self.scan_start_time)
            h = elapsed // 3600
            m = (elapsed % 3600) // 60
            s = elapsed % 60
            elapsed_str = f"{h:02d}:{m:02d}:{s:02d}"
            start_str = time.strftime("%H:%M:%S", time.localtime(self.scan_start_time))

            self["status"].setText(
                f"PID {current_pid} ({self.current_idx + 1}/{total})  "
                f"OK: {self.ok_count}/{total}  "
                f"FALSE: {self.fail_count}/{total}  "
                f"Start: {start_str}  Elapsed: {elapsed_str}"
            )

    def onAnalyzeClosed(self, retval):
        print(f"[AutoAbertisScan] astra analyze closed, retval={retval}")

    def onProbeWaitDone(self):
        if self.scanning:
            self.startNextPid()

    def nextAfterError(self):
        self.fail_count += 1
        self.current_idx += 1
        if self.scanning:
            self.probe_timer.start(500, True)

    # -------------------- kraj skeniranja --------------------
    def finishScan(self):
        self.scanning = False
        self.status_timer.stop()
        self["status"].setText("Scan finished")

        out_path = f"/tmp/abertis_scan_results_{time.strftime('%Y%m%d_%H%M%S')}.json"
        with open(out_path, "w") as f:
            json.dump(self.scan_results, f, indent=2)
        self.log(f"Results saved: {out_path}")

        try:
            bouquet_path = self.generateBouquet()
            self.log(f"Bouquet created: {bouquet_path}")
            db = eDVBDB.getInstance()
            db.reloadServicelist()
            db.reloadBouquets()
            self.log("eDVBDB reloaded")
        except Exception as e:
            self.log(f"Bouquet error: {e}")

        self.session.open(MessageBox,
                          f"Scan complete!\nFound: {len(self.scan_results)} programs\nResults: {out_path}",
                          MessageBox.TYPE_INFO, timeout=6)

    # -------------------- generisanje bouquet-a --------------------
    def parse_ref_parts(self, ref):
        parts = ref.split(":")
        if len(parts) < 7:
            return None
        return {
            "sid": int(parts[3], 16),
            "tsid": int(parts[4], 16),
            "onid": int(parts[5], 16),
            "ns": int(parts[6], 16),
        }
    def finishScan(self):
        self.scanning = False
        self.status_timer.stop()
        self["status"].setText("Scan finished")

        # Ponovo parsiraj sve raw logove da bi uhvatio sva imena iz SDT-a
        try:
            raw_dir = "/tmp/abertis_scan_raw"
            if os.path.isdir(raw_dir):
                self.scan_results = []
                for fname in sorted(os.listdir(raw_dir)):
                    if not fname.startswith("pid") or not fname.endswith(".log"):
                        continue
                    pid_str = fname[3:-4]
                    try:
                        pid = int(pid_str)
                    except:
                        continue
                    with open(os.path.join(raw_dir, fname), "r", errors="ignore") as f:
                        text = f.read()
                    programs = parse_astra_analyze_output(text)

                    # nađi purtator_ref i channel_url za ovaj pid iz queue
                    purtator_ref = ""
                    channel_url = ""
                    for q in self.queue:
                        if q["pid"] == pid:
                            purtator_ref = q["purtator_ref"]
                            channel_url = q["channel_url"]
                            break

                    for p in programs:
                        self.scan_results.append({
                            "source_pid": pid,
                            "purtator_ref": purtator_ref,
                            "program_id": p["sid"],
                            "name": p.get("name", ""),
                            "provider": p.get("provider", ""),
                            "type": p.get("type", "TV"),
                            "tsid": p.get("tsid"),
                            "onid": p.get("onid"),
                            "streams": p.get("streams", []),
                            "channel_url": channel_url,
                        })
                self.log(f"Re-parsed raw logs: {len(self.scan_results)} programs")
        except Exception as e:
            self.log(f"Re-parse error: {e}")

        out_path = f"/tmp/abertis_scan_results_{time.strftime('%Y%m%d_%H%M%S')}.json"
        with open(out_path, "w") as f:
            json.dump(self.scan_results, f, indent=2)
        self.log(f"Results saved: {out_path}")

        try:
            bouquet_path = self.generateBouquet()
            self.log(f"Bouquet created: {bouquet_path}")
            db = eDVBDB.getInstance()
            db.reloadServicelist()
            db.reloadBouquets()
            self.log("eDVBDB reloaded")
        except Exception as e:
            self.log(f"Bouquet error: {e}")

        self.session.open(MessageBox,
                          f"Scan complete!\nFound: {len(self.scan_results)} programs\nResults: {out_path}",
                          MessageBox.TYPE_INFO, timeout=6)

    def generateBouquet(self):
        bouquet_file = "/etc/enigma2/userbouquet.abertis_auto.tv"
        lines = [f"#NAME • 30,0 W - Abertis DTT Sat (Auto Scanner {time.strftime('%Y-%m-%d')})\n"]

        # Mapa: source_pid -> frekvencija u MHz
        # Na osnovu tvog ručnog buketa / abstraslonikmod.txt
        pid_to_freq_mhz = {
            301: 11653, 303: 11653,
            420: 11675, 421: 11675, 423: 11675,
            701: 12549, 702: 12549, 703: 12549,
            801: 11502,
            2025: 11222, 2026: 11222, 2027: 11222, 2028: 11222, 2050: 11222, 2060: 11222,
            2270: 11302, 2271: 11302, 2272: 11302, 2273: 11302, 2274: 11302,
            2302: 11347, 2303: 11347, 2305: 11347, 2306: 11347, 2308: 11347,
            2520: 11382, 2521: 11382, 2522: 11382, 2523: 11382, 2524: 11382,
            8000: 12671, 8004: 12671, 8005: 12671, 8006: 12671,
            8001: 12631, 8002: 12631, 8003: 12631,
            8008: 12584, 8009: 12600,
        }

        by_pid = {}
        for r in self.scan_results:
            by_pid.setdefault(r["source_pid"], []).append(r)

        for source_pid in sorted(by_pid.keys()):
            entries = by_pid[source_pid]

            freq_mhz = pid_to_freq_mhz.get(source_pid, 0)
            if freq_mhz == 0:
                continue  # nepoznata frekvencija — preskoči
            freq_hex = format(freq_mhz, 'X')  # npr. 11653 -> 2D85
            pid_hex = format(source_pid, 'X')  # npr. 303 -> 12F

            # URL
            base_url = entries[0]["channel_url"].replace("127.0.0.1", "localhost")
            url_enc = base_url.replace(":", "%3a")
            # PID 8008 je T2-MI (PLP0) — u buketu mora ići na pid8008plp0 izlaz
            if source_pid == 8008:
                base_url = "http://localhost:9999/abertis/pid8008plp0"
                url_enc = base_url.replace(":", "%3a")

            # TV i Radio
            tv_entries = [r for r in entries if r.get("type", "TV") != "RADIO"]
            radio_entries = [r for r in entries if r.get("type", "TV") == "RADIO"]

            # Marker (opciono — tvoj ručni ima frekvenciju i PID u nazivu)
            marker = f"(TV) {freq_mhz} H {pid_hex} (PID {source_pid})"
            lines.append(f'#SERVICE 1:64:1F:0:0:0:0:0:0:0::{marker}\n')
            lines.append(f'#DESCRIPTION {marker}\n')

            seen = set()
            for r in (tv_entries + radio_entries):
                sid = r.get("program_id")
                if sid is None or sid in seen:
                    continue
                seen.add(sid)

                name = (r.get("name") or "").strip()
                if not name or name.startswith("SID "):
                    continue

                ch_type = r.get("type", "TV")
                stype = 1 if ch_type == "TV" else 2

                # SID u hex
                sid_hex = format(sid, 'X')

                label = f"{name} [{source_pid}]"
                line = (f'#SERVICE 1:0:{stype}:{sid_hex}:{freq_hex}:{pid_hex}:0:0:0:0:'
                        f'{url_enc}:{label}\n')
                line += f'#DESCRIPTION {label}\n'
                lines.append(line)

        with open(bouquet_file, "w") as f:
            f.writelines(lines)

        self.registerBouquet("userbouquet.abertis_auto.tv")
        return bouquet_file

    def registerBouquet(self, filename):
        bouquets_tv = "/etc/enigma2/bouquets.tv"
        marker = f"#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET \"{filename}\" ORDER BY bouquet\n"
        if not os.path.exists(bouquets_tv):
            return
        with open(bouquets_tv, "r") as f:
            content = f.read()
        if filename in content:
            return
        with open(bouquets_tv, "a") as f:
            f.write(marker)

    def keyClose(self):
        if self.scanning:
            self.session.openWithCallback(
                self._confirmClose,
                MessageBox,
                "Scan in progress. Stop and close?",
                MessageBox.TYPE_YESNO
            )
        else:
            self.close()

    def _confirmClose(self, answer):
        if answer:
            self._abortCurrent()
            self.scanning = False
            self.close()


# -------------------- parser za .txt --------------------
def parse_astra_txt(filepath):
    print("[Parser] Opening file:", filepath)
    with open(filepath, "r", encoding="utf-8", errors="ignore") as f:
        content = f.read()

    print("[Parser] Content length:", len(content))
    content = re.sub(r'--.*', '', content)
    print("[Parser] After comment strip:", len(content))

    results = []
    blocks = content.split("make_channel(")
    print("[Parser] Blocks count:", len(blocks) - 1)

    for idx, block in enumerate(blocks[1:]):
        m_name = re.search(r'name\s*=\s*"([^"]+)"', block)
        name = m_name.group(1) if m_name else "Unknown"

        m_input = re.search(r'input\s*=\s*\{\s*"([^"]+)"', block)
        input_url = m_input.group(1) if m_input else ""

        if ":8001/" in input_url:
            purtator_ref = input_url.split(":8001/", 1)[1].rstrip("/")
        else:
            m_ref = re.search(r':8001/([^"\s]+)', input_url)
            purtator_ref = m_ref.group(1).rstrip("/") if m_ref else ""

        m_cmd = re.search(r'command\s*=\s*"([^"]+)"', block)
        command = m_cmd.group(1) if m_cmd else ""
        m_pid = re.search(r'abertis\s+(\d+)', command)
        pid = int(m_pid.group(1)) if m_pid else None

        m_out = re.search(r'output\s*=\s*\{\s*"([^"]+)"', block)
        output_url = m_out.group(1) if m_out else ""
        # u parse_astra_txt(), unutar petlje za svaki blok, posle:
        channel_url = output_url.replace("0.0.0.0", "127.0.0.1")

        # DODAJ:
        if pid == 8008:
            channel_url = "http://127.0.0.1:9999/abertis/pid8008plp0"

        if idx == 0:
            print("[Parser] Block 0 sample:", repr(block[:300]))
            print("[Parser] name:", name)
            print("[Parser] input_url:", input_url)
            print("[Parser] purtator_ref:", purtator_ref)
            print("[Parser] command:", command)
            print("[Parser] pid:", pid)
            print("[Parser] output_url:", output_url)
            print("[Parser] channel_url:", channel_url)

        if pid is None or not purtator_ref:
            print(f"[Parser] Skipping block {idx}: pid={pid}, purtator_ref={repr(purtator_ref)}")
            continue

        results.append({
            "pid": pid,
            "name": name,
            "purtator_ref": purtator_ref,
            "input_url": input_url,
            "command": command,
            "output_url": output_url,
            "channel_url": channel_url,
        })

    print("[Parser] Results:", len(results))
    if results:
        print("[Parser] First result:", results[0])
    return results

# -------------------- parser za astra --analyze --------------------
def parse_astra_analyze_output(text):
    """
    Parsira izlaz `astra --analyze <url>`.
    Koristi SDT SID kao primarni ključ (za #SERVICE referencu), a PMT PNR
    za stream-ove ako se poklapa sa SID-om.
    """
    sdt_map = {}
    sdt_tsid = None
    current_sid = None
    for line in text.splitlines():
        if "SDT:" not in line:
            continue
        s = line.split("SDT:", 1)[1].strip()

        m_tsid = re.match(r'tsid:\s*(\d+)', s)
        if m_tsid:
            sdt_tsid = int(m_tsid.group(1))
            current_sid = None
            continue

        m_sid = re.match(r'sid:\s*(\d+)', s)
        if m_sid:
            current_sid = int(m_sid.group(1))
            if current_sid not in sdt_map:
                sdt_map[current_sid] = {"name": "", "provider": ""}
            continue

        if current_sid is None:
            continue

        m_svc = re.match(r'Service:\s*(.+)', s)
        if m_svc:
            sdt_map[current_sid]["name"] = m_svc.group(1).strip()
            continue

        m_prov = re.match(r'Provider:\s*(.+)', s)
        if m_prov:
            sdt_map[current_sid]["provider"] = m_prov.group(1).strip()
            continue

    pmt_map = {}
    current_pnr = None
    for line in text.splitlines():
        if "PMT:" in line:
            s = line.split("PMT:", 1)[1].strip()
            m_pnr = re.match(r'pnr:\s*(\d+)', s)
            if m_pnr:
                current_pnr = int(m_pnr.group(1))
                if current_pnr not in pmt_map:
                    pmt_map[current_pnr] = {"video": False, "audio": False, "streams": []}
                continue

        if current_pnr is None:
            continue

        m_vid = re.search(r'VIDEO:\s*pid:\s*(\d+)\s*type:\s*([^,]+)', line)
        if m_vid:
            pmt_map[current_pnr]["video"] = True
            pmt_map[current_pnr]["streams"].append({
                "kind": "video", "pid": int(m_vid.group(1)), "type": m_vid.group(2).strip()
            })
            continue

        m_aud = re.search(r'AUDIO:\s*pid:\s*(\d+)\s*type:\s*([^,]+)', line)
        if m_aud:
            pmt_map[current_pnr]["audio"] = True
            pmt_map[current_pnr]["streams"].append({
                "kind": "audio", "pid": int(m_aud.group(1)), "type": m_aud.group(2).strip()
            })
            continue

    radio_keywords = [
        "RADIO", "FM", "RNE", "COPE", "SER", "ONDA", "MELODIA", "MELODÍA",
        "CATRADIO", "CATINFO", "CATMUSIC", "ICAT", "BOM RADIO", "CADENA",
        "MARCA", "CLASICA", "CLÁSICA", "EXTERIOR", "RADIO 4", "RADIO 5"
    ]

    programs = []

    # 1) Prvo svi SID-ovi iz SDT-a (imena i provajderi)
    for sid in sorted(sdt_map.keys()):
        info = sdt_map[sid]
        pmt = pmt_map.get(sid, {"video": False, "audio": False, "streams": []})
        name = info["name"] or f"SID {sid}"

        if pmt["video"]:
            ch_type = "TV"
        elif pmt["audio"] and not pmt["video"]:
            ch_type = "RADIO"
        else:
            is_radio = any(k in name.upper() for k in radio_keywords)
            ch_type = "RADIO" if is_radio else "TV"

        programs.append({
            "sid": sid,
            "name": name,
            "provider": info["provider"],
            "type": ch_type,
            "tsid": sdt_tsid,
            "onid": None,
            "streams": pmt["streams"],
        })

    # 2) SID-ovi koji su samo u PMT-u (nemaju SDT) — dodaj sa SID xxx
    for pnr in sorted(pmt_map.keys()):
        if pnr in sdt_map:
            continue
        pmt = pmt_map[pnr]
        name = f"SID {pnr}"
        if pmt["video"]:
            ch_type = "TV"
        elif pmt["audio"]:
            ch_type = "RADIO"
        else:
            ch_type = "TV"
        programs.append({
            "sid": pnr,
            "name": name,
            "provider": "",
            "type": ch_type,
            "tsid": sdt_tsid,
            "onid": None,
            "streams": pmt["streams"],
        })

    return programs
