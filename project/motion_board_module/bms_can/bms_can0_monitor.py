#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import atexit
import signal
import socket
import struct
import threading
import time
import tkinter as tk
from tkinter import ttk, messagebox

CAN_INTERFACE = "can0"
CAN_EFF_FLAG = 0x80000000
CAN_EFF_MASK = 0x1FFFFFFF
CAN_FRAME_FMT = "=IB3x8s"
CAN_FRAME_SIZE = struct.calcsize(CAN_FRAME_FMT)
START_ID = 0x87
STOP_ID = 0x86
GUI_UPDATE_MS = 100
STALE_WARNING_S = 1.0
STALE_ERROR_S = 3.0


def u16be(data): return int.from_bytes(data[:2], "big", signed=False)
def u32be(data): return int.from_bytes(data[:4], "big", signed=False)
def s32be(data): return int.from_bytes(data[:4], "big", signed=True)

def bit_names(value, mapping):
    return [name for bit, name in mapping.items() if value & (1 << bit)]

SW_EVENT1_BITS = {15:"CUTP",14:"DUTP",13:"CFBF",12:"FET_COTP",11:"FET_DOTP",10:"COTP",9:"DOTP",7:"SCP",6:"DOCP2",5:"DOCP1",4:"COCP",3:"UVP2",2:"UVP1",1:"OVP2",0:"OVP1"}
SW_EVENT2_BITS = {1:"PrsDSG status",0:"C+ int status"}
HW_EVENT1_BITS = {15:"PF DSG IMB",14:"PF SCP-3times",13:"PF FET",12:"PF IMB",11:"PF UV",10:"PF OV",9:"PF",8:"SCP2",6:"AFE fault",5:"SCP",4:"DOCP2",3:"DOCP1",2:"COCP",1:"UVP",0:"OVP"}
HW_EVENT2_BITS = {5:"PreDSG fail",4:"Pack UV",3:"Pack OV",2:"CFET fail",1:"DFET fail",0:"Fan fault"}
AFE_STATUS1_BITS = {7:"CHGRIN_FLAG",6:"SPIWDT_FLAG",5:"TRG_SCAN_FLAG",4:"OVP_FLAG",3:"COCP_FLAG",2:"DOC1P_FLAG",1:"DOC2P_FLAG",0:"SCP_FLAG"}
AFE_STATUS2_BITS = {2:"CONSE_CADC_RDY_FLAG",1:"UV_FLAG",0:"IN_DSG_FLAG"}


class BMSState:
    def __init__(self):
        self.lock = threading.Lock()
        self.values = {
            "cells_mv": [None]*8,
            "thm0_c": None, "thm1_c": None, "thm2_c": None, "internal_c": None,
            "pack_mv": None, "battery_mv": None, "current_ma": None,
            "max_cell_mv": None, "min_cell_mv": None,
            "soc_pct": None, "soh_pct": None, "dsg_time_s": None,
            "coulomb_usage": None, "cycle_count": None, "coulomb_mah": None,
            "mcu_status": None, "diag_state": None, "sw_events": None,
            "hw_events": None, "afe1": None, "afe2": None,
            "last_id": None, "last_rx": None, "rx_count": 0,
        }

    def update_frame(self, can_id, data):
        with self.lock:
            v = self.values
            v["last_id"] = can_id
            v["last_rx"] = time.monotonic()
            v["rx_count"] += 1

            if 0x01 <= can_id <= 0x08 and len(data) >= 2:
                v["cells_mv"][can_id-1] = u16be(data)
            elif can_id == 0x13 and len(data) >= 2:
                v["thm0_c"] = u16be(data)*0.1
            elif can_id == 0x14 and len(data) >= 2:
                v["thm1_c"] = u16be(data)*0.1
            elif can_id == 0x15 and len(data) >= 2:
                v["thm2_c"] = u16be(data)*0.1
            elif can_id == 0x18 and len(data) >= 2:
                v["internal_c"] = u16be(data)*0.1
            elif can_id == 0x1A and len(data) >= 2:
                v["pack_mv"] = u16be(data)
            elif can_id == 0x1B and len(data) >= 2:
                v["battery_mv"] = u16be(data)
            elif can_id == 0x39 and len(data) >= 4:
                v["current_ma"] = s32be(data)
            elif can_id == 0x45 and len(data) >= 2:
                v["max_cell_mv"] = u16be(data)
            elif can_id == 0x46 and len(data) >= 2:
                v["min_cell_mv"] = u16be(data)
            elif can_id == 0x5E and len(data) >= 2:
                raw = u16be(data)
                names = bit_names(raw, AFE_STATUS1_BITS)
                v["afe1"] = ", ".join(names) if names else "OK"
            elif can_id == 0x61 and len(data) >= 2:
                raw = u16be(data)
                names = bit_names(raw, AFE_STATUS2_BITS)
                v["afe2"] = ", ".join(names) if names else "OK"
            elif can_id == 0x8B and len(data) >= 4:
                names = bit_names(u16be(data[0:2]), SW_EVENT1_BITS) + bit_names(u16be(data[2:4]), SW_EVENT2_BITS)
                v["sw_events"] = ", ".join(names) if names else "None"
            elif can_id == 0x93 and len(data) >= 4:
                st1, st2 = u16be(data[0:2]), u16be(data[2:4])
                afe_mode = {0:"Active",1:"Standby",2:"Shutdown"}.get((st1>>9)&3, "Reserved")
                pre_mode = {0:"PRE CHG & DSG OFF",1:"PRE CHG ON",2:"PRE DSG ON"}.get((st1>>12)&3, "Reserved")
                flags = []
                for bit,name in [(0,"CAN BL"),(1,"Fully DSG"),(2,"Fully CHG"),(15,"Fake Shutdown")]:
                    if st1 & (1<<bit): flags.append(name)
                for bit,name in [(0,"Load On"),(1,"Charger On"),(4,"Pick up mode"),(5,"Cycle to full"),(6,"Cycle to empty"),(9,"Boot from shutdown"),(10,"SW DSG Ctrl"),(11,"SW CHG Ctrl")]:
                    if st2 & (1<<bit): flags.append(name)
                v["mcu_status"] = f"AFE={afe_mode}; PRE={pre_mode}; Flags={', '.join(flags) if flags else 'None'}; raw=0x{st1:04X}/0x{st2:04X}"
            elif can_id == 0x94 and len(data) >= 2:
                raw = u16be(data)
                mapping = {5:"FW idle mode",4:"FW chg mode",3:"FW dsg mode",2:"Idle mode",1:"CHG mode",0:"DSG mode"}
                names = bit_names(raw, mapping)
                v["diag_state"] = ", ".join(names) if names else "None"
            elif can_id == 0xAB and len(data) >= 4:
                names = bit_names(u16be(data[0:2]), HW_EVENT1_BITS) + bit_names(u16be(data[2:4]), HW_EVENT2_BITS)
                v["hw_events"] = ", ".join(names) if names else "None"
            elif can_id == 0xCB and len(data) >= 8:
                v["soc_pct"] = u16be(data[0:2]) * 0.1
                v["soh_pct"] = float(u16be(data[2:4]))
                v["dsg_time_s"] = u16be(data[4:6])
                v["coulomb_usage"] = u16be(data[6:8])
            elif can_id == 0xCC and len(data) >= 8:
                v["cycle_count"] = u32be(data[0:4])
                v["coulomb_mah"] = u32be(data[4:8])

    def snapshot(self):
        with self.lock:
            out = dict(self.values)
            out["cells_mv"] = list(self.values["cells_mv"])
            return out


class BMSCan:
    def __init__(self, interface, state):
        self.interface = interface
        self.state = state
        self.sock = None
        self.running = threading.Event()
        self.rx_thread = None
        self.tx_lock = threading.Lock()
        self.stop_sent = False

    def open(self):
        self.sock = socket.socket(socket.PF_CAN, socket.SOCK_RAW, socket.CAN_RAW)
        self.sock.settimeout(0.2)
        self.sock.bind((self.interface,))

    def send_ext(self, can_id, payload=b""):
        if self.sock is None: return
        frame = struct.pack(CAN_FRAME_FMT, (can_id & CAN_EFF_MASK)|CAN_EFF_FLAG, len(payload), payload.ljust(8,b"\x00"))
        with self.tx_lock:
            self.sock.send(frame)

    def start(self):
        self.open()
        self.send_ext(START_ID)
        print(f"[BMS] START sent: EXT 0x{START_ID:X}, DLC=0")
        self.running.set()
        self.rx_thread = threading.Thread(target=self._rx_loop, daemon=True)
        self.rx_thread.start()

    def _rx_loop(self):
        while self.running.is_set():
            try:
                raw = self.sock.recv(CAN_FRAME_SIZE)
            except socket.timeout:
                continue
            except OSError:
                break
            if len(raw) != CAN_FRAME_SIZE: continue
            can_id_raw, dlc, payload = struct.unpack(CAN_FRAME_FMT, raw)
            if not (can_id_raw & CAN_EFF_FLAG): continue
            self.state.update_frame(can_id_raw & CAN_EFF_MASK, payload[:min(dlc,8)])

    def stop(self):
        if self.stop_sent: return
        self.stop_sent = True
        try:
            if self.sock is not None:
                self.send_ext(STOP_ID)
                print(f"[BMS] STOP sent: EXT 0x{STOP_ID:X}, DLC=0")
                time.sleep(0.03)
        except Exception as e:
            print(f"[BMS] STOP send failed: {e}")
        self.running.clear()
        if self.rx_thread and self.rx_thread.is_alive():
            self.rx_thread.join(timeout=0.5)
        if self.sock is not None:
            try: self.sock.close()
            except OSError: pass
            self.sock = None


class App:
    def __init__(self, root):
        self.root = root
        self.root.title("Jeff-8S3P BMS Monitor - CAN0")
        self.root.geometry("1050x700")
        self.state = BMSState()
        self.can = BMSCan(CAN_INTERFACE, self.state)
        self.closing = False
        self.vars = {}
        self._build_ui()
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        signal.signal(signal.SIGINT, self._sigint)
        atexit.register(self._atexit)
        try:
            self.can.start()
        except Exception as e:
            messagebox.showerror("CAN error", f"Cannot open {CAN_INTERFACE}:\n{e}\n\nConfigure it first:\nsudo ip link set can0 down\nsudo ip link set can0 type can bitrate 500000\nsudo ip link set can0 up")
            self.root.after(10, self.close)
            return
        self.root.after(GUI_UPDATE_MS, self._refresh)

    def _val(self, parent, row, col, label):
        ttk.Label(parent, text=label).grid(row=row,column=col*2,sticky="w",padx=(8,4),pady=4)
        var=tk.StringVar(value="--")
        ttk.Label(parent,textvariable=var,width=22,anchor="e",relief="sunken",padding=(5,2)).grid(row=row,column=col*2+1,sticky="ew",padx=(0,8),pady=4)
        return var

    def _build_ui(self):
        top=ttk.Frame(self.root,padding=8); top.pack(fill="x")
        ttk.Label(top,text="Jeff-8S3P Battery Status",font=("TkDefaultFont",16,"bold")).pack(side="left")
        self.conn=tk.StringVar(value="CAN0: starting..."); ttk.Label(top,textvariable=self.conn).pack(side="right")
        nb=ttk.Notebook(self.root); nb.pack(fill="both",expand=True,padx=8,pady=(0,8))

        ov=ttk.Frame(nb,padding=10); nb.add(ov,text="Overview")
        for c in range(4): ov.columnconfigure(c,weight=1)
        for key,row,col,label in [
            ("pack",0,0,"Pack Voltage"),("battery",0,1,"Battery Voltage"),("current",1,0,"System Current"),("power",1,1,"Approx. Power"),
            ("soc",2,0,"SOC"),("soh",2,1,"SOH"),("cycle",3,0,"Cycle Count"),("coulomb",3,1,"Coulomb"),
            ("dsg_time",4,0,"DSG Operating Time"),("coulomb_usage",4,1,"Coulomb Usage Raw"),("max_cell",5,0,"Max Cell"),("min_cell",5,1,"Min Cell"),("spread",6,0,"Cell Spread")]:
            self.vars[key]=self._val(ov,row,col,label)

        ct=ttk.Frame(nb,padding=10); nb.add(ct,text="Cells / Temperature")
        for c in range(4): ct.columnconfigure(c,weight=1)
        for i in range(8): self.vars[f"cell{i+1}"]=self._val(ct,i//2,i%2,f"Cell {i+1}")
        self.vars["thm0"]=self._val(ct,5,0,"THM0 (CELL1)"); self.vars["thm1"]=self._val(ct,5,1,"THM1 (CELL2)")
        self.vars["thm2"]=self._val(ct,6,0,"THM2 (FET)"); self.vars["internal"]=self._val(ct,6,1,"Internal Temp.")

        st=ttk.Frame(nb,padding=10); nb.add(st,text="Status / Events"); st.columnconfigure(1,weight=1)
        for row,(label,key) in enumerate([("MCU Status","mcu"),("Diagnostic State","diag"),("AFE Status","afe"),("SW Events","sw"),("HW Events","hw")]):
            ttk.Label(st,text=label).grid(row=row,column=0,sticky="nw",padx=(5,8),pady=6)
            var=tk.StringVar(value="--"); self.vars[key]=var
            ttk.Label(st,textvariable=var,anchor="w",justify="left",wraplength=760,relief="sunken",padding=5).grid(row=row,column=1,sticky="ew",pady=6)

        bottom=ttk.Frame(self.root,padding=(10,0,10,8)); bottom.pack(fill="x")
        self.rx=tk.StringVar(value="RX: 0"); ttk.Label(bottom,textvariable=self.rx).pack(side="left")
        ttk.Label(bottom,text="Startup: EXT 0x87 / Shutdown: EXT 0x86").pack(side="right")

    @staticmethod
    def mv(x): return "--" if x is None else f"{x/1000:.3f} V ({x} mV)"
    @staticmethod
    def temp(x): return "--" if x is None else f"{x:.1f} °C"

    def _refresh(self):
        if self.closing: return
        v=self.state.snapshot()
        for i,x in enumerate(v["cells_mv"],1): self.vars[f"cell{i}"].set(self.mv(x))
        self.vars["thm0"].set(self.temp(v["thm0_c"])); self.vars["thm1"].set(self.temp(v["thm1_c"])); self.vars["thm2"].set(self.temp(v["thm2_c"])); self.vars["internal"].set(self.temp(v["internal_c"]))
        self.vars["pack"].set(self.mv(v["pack_mv"])); self.vars["battery"].set(self.mv(v["battery_mv"]))
        if v["current_ma"] is None:
            self.vars["current"].set("--"); self.vars["power"].set("--")
        else:
            self.vars["current"].set(f"{v['current_ma']/1000:+.3f} A ({v['current_ma']:+d} mA)")
            vmv=v["battery_mv"] if v["battery_mv"] is not None else v["pack_mv"]
            self.vars["power"].set("--" if vmv is None else f"{(vmv/1000)*(v['current_ma']/1000):+.2f} W")
        self.vars["soc"].set("--" if v["soc_pct"] is None else f"{v['soc_pct']:.1f} %")
        self.vars["soh"].set("--" if v["soh_pct"] is None else f"{v['soh_pct']:.0f} %")
        self.vars["cycle"].set("--" if v["cycle_count"] is None else str(v["cycle_count"]))
        self.vars["coulomb"].set("--" if v["coulomb_mah"] is None else f"{v['coulomb_mah']} mAh")
        self.vars["dsg_time"].set("--" if v["dsg_time_s"] is None else f"{v['dsg_time_s']} s")
        self.vars["coulomb_usage"].set("--" if v["coulomb_usage"] is None else f"0x{v['coulomb_usage']:04X}")
        self.vars["max_cell"].set(self.mv(v["max_cell_mv"])); self.vars["min_cell"].set(self.mv(v["min_cell_mv"]))
        cells=[x for x in v["cells_mv"] if x is not None]; self.vars["spread"].set("--" if len(cells)<2 else f"{max(cells)-min(cells)} mV")
        self.vars["mcu"].set(v["mcu_status"] or "--"); self.vars["diag"].set(v["diag_state"] or "--")
        afe=[]
        if v["afe1"]: afe.append("AFE1: "+v["afe1"])
        if v["afe2"]: afe.append("AFE2: "+v["afe2"])
        self.vars["afe"].set(" | ".join(afe) if afe else "--")
        self.vars["sw"].set(v["sw_events"] or "--"); self.vars["hw"].set(v["hw_events"] or "--")
        last_id_text = "--" if v["last_id"] is None else f"0x{v['last_id']:X}"
        self.rx.set(f"RX: {v['rx_count']}   Last ID: {last_id_text}")
        if v["last_rx"] is None: self.conn.set("can0: waiting for BMS...")
        else:
            age=time.monotonic()-v["last_rx"]
            self.conn.set(f"can0: ONLINE age={age*1000:.0f} ms" if age<STALE_WARNING_S else (f"can0: STALE age={age:.1f}s" if age<STALE_ERROR_S else f"can0: NO DATA age={age:.1f}s"))
        self.root.after(GUI_UPDATE_MS,self._refresh)

    def _sigint(self,*_):
        try: self.root.after(0,self.close)
        except tk.TclError: self.close()
    def _atexit(self):
        try: self.can.stop()
        except Exception: pass
    def close(self):
        if self.closing: return
        self.closing=True
        try: self.can.stop()
        finally:
            try: self.root.destroy()
            except tk.TclError: pass


def main():
    root=tk.Tk(); app=App(root)
    try: root.mainloop()
    finally: app.close()

if __name__ == "__main__":
    main()
