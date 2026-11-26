#!/bin/bash
# VeresÖTE szerver – hardverfelmérő szkript
# Futtatás egy Linux live USB-ről (pl. Debian live), a célgépen:
#   sudo bash hw-felmeres.sh
# Eredmény: hw-jelentes-<dátum>.txt a szkript mappájában (pl. az USB-n).
# A szkript SEMMIT nem módosít a gépen, csak adatokat olvas ki.

OUT="$(dirname "$(readlink -f "$0")")/hw-jelentes-$(date +%Y%m%d-%H%M).txt"
# Ha az USB csak olvasható (pl. ISO-ból írt live USB), a home mappába mentünk.
touch "$OUT" 2>/dev/null || OUT="$HOME/hw-jelentes-$(date +%Y%m%d-%H%M).txt"

if [ "$(id -u)" -ne 0 ]; then
  echo "FIGYELEM: nem rootként fut – néhány adat (BIOS, memóriamodulok) hiányozni fog."
  echo "Javasolt: sudo bash $0"
fi

section() { printf '\n===== %s =====\n' "$1"; }
run() {   # parancs futtatása, ha létezik
  if command -v "$1" >/dev/null 2>&1; then "$@" 2>&1; else echo "($1 nem elérhető ezen a live rendszeren)"; fi
}

{
  echo "VeresÖTE hardverjelentés – $(date -Is)"

  section "Gép és BIOS"
  for f in sys_vendor product_name product_version product_serial bios_vendor bios_version bios_date board_name; do
    printf '%-16s %s\n' "$f:" "$(cat /sys/class/dmi/id/$f 2>/dev/null || echo '-')"
  done
  [ -d /sys/firmware/efi ] && echo "Indítási mód:    UEFI" || echo "Indítási mód:    Legacy/CSM (BIOS)"
  if command -v mokutil >/dev/null 2>&1; then echo "Secure Boot:     $(mokutil --sb-state 2>&1)"; fi

  section "Processzor (lscpu)"
  run lscpu
  echo
  echo "Fontos képességek:"
  grep -qw vmx /proc/cpuinfo && echo "  VT-x (virtualizáció): VAN" || echo "  VT-x (virtualizáció): nincs / BIOS-ban kikapcsolva"
  grep -qw aes /proc/cpuinfo && echo "  AES-NI (gyors titkosítás): VAN" || echo "  AES-NI: nincs"
  grep -qw avx /proc/cpuinfo && echo "  AVX: VAN" || echo "  AVX: nincs"
  grep -qw avx2 /proc/cpuinfo && echo "  AVX2: VAN" || echo "  AVX2: nincs (3. gen. Core-on ez várható)"

  section "Memória (free -h)"
  run free -h
  if command -v dmidecode >/dev/null 2>&1 && [ "$(id -u)" -eq 0 ]; then
    echo; echo "Memóriamodulok és foglalatok:"
    dmidecode -t memory | grep -E 'Maximum Capacity|Number Of Devices|^\s+(Size|Locator|Speed|Type|Manufacturer|Part Number):' | sed 's/^\s*/  /'
  fi

  section "Háttértárak (lsblk)"
  run lsblk -o NAME,SIZE,TYPE,ROTA,TRAN,MODEL,SERIAL,FSTYPE,LABEL,MOUNTPOINTS
  echo "(ROTA=0 → SSD, ROTA=1 → forgó HDD)"
  if command -v smartctl >/dev/null 2>&1; then
    for d in $(lsblk -dno NAME,TYPE | awk '$2=="disk"{print $1}'); do
      echo; echo "--- SMART: /dev/$d ---"
      smartctl -i -H -A "/dev/$d" | grep -Ei 'model|capacity|sata version|health|Power_On_Hours|Reallocated|Wear|Total_LBAs_Written|result'
    done
  else
    echo "(smartctl nincs telepítve – lemezállapot kihagyva; telepítés: sudo apt install smartmontools)"
  fi
  echo; echo "SATA-kapcsolati sebességek:"
  dmesg 2>/dev/null | grep -Ei 'SATA link up' || echo "  (dmesg nem olvasható – rootként futtasd)"

  section "Hálózat"
  run lspci -nn | grep -Ei 'ethernet|network|wireless'
  echo
  run ip -br link
  echo
  run ip -br addr
  for i in /sys/class/net/*; do
    n=$(basename "$i"); [ "$n" = lo ] && continue
    printf '  %s: sebesség=%s Mb/s, állapot=%s\n' "$n" "$(cat "$i/speed" 2>/dev/null || echo ?)" "$(cat "$i/operstate" 2>/dev/null)"
  done
  echo; echo "Internet-elérés és nyilvános IP:"
  if command -v curl >/dev/null 2>&1; then
    echo "  Nyilvános IP: $(curl -s --max-time 5 https://ifconfig.me || echo 'nem sikerült lekérdezni')"
  fi
  echo "  Alapértelmezett átjáró: $(ip route 2>/dev/null | awk '/^default/{print $3; exit}')"

  section "Összes PCI eszköz"
  run lspci

  section "USB eszközök"
  run lsusb

  section "TPM és Intel AMT/ME"
  ls /sys/class/tpm/ 2>/dev/null && cat /sys/class/tpm/tpm*/tpm_version_major 2>/dev/null | sed 's/^/  TPM verzió: /' || echo "  TPM: nem látszik (BIOS-ban lehet kikapcsolva)"
  lspci 2>/dev/null | grep -Ei 'MEI|Management Engine|KT Controller' || echo "  Intel ME/AMT eszköz nem látszik"

  section "Hőmérséklet"
  for z in /sys/class/thermal/thermal_zone*/temp; do
    [ -r "$z" ] && echo "  $(cat "${z%temp}type"): $(( $(cat "$z") / 1000 )) °C"
  done
  run sensors 2>/dev/null | head -30

  echo; echo "===== VÉGE ====="
} > "$OUT"

echo
echo "Kész! A jelentés helye: $OUT"
echo "Másold át egy USB-re vagy nyisd meg, és illeszd be a beszélgetésbe."
