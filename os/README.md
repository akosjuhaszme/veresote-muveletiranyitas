# VeresÖTE szerver-disztribúció (előkészítés alatt)

Cél: bootolható USB-telepítő, ami egy HP Compaq Elite 8300 SFF gépre
felügyelet nélkül feltelepíti a Debian-alapú szervert és az alkalmazást.

## 1. lépés – hardverfelmérés

1. Tölts le egy Debian live képfájlt (pl. `debian-live-13.x.x-amd64-standard.iso`
   vagy grafikus felülettel `...-xfce.iso`) a debian.org-ról.
2. Írd ki USB-re (Windows: Rufus vagy balenaEtcher; Linux: `dd` vagy Etcher).
3. Másold a `hw-felmeres.sh` fájlt egy **másik**, normál (FAT32) pendrive-ra.
4. Indítsd a HP-t a live USB-ről (bekapcsoláskor **F9** = indítóeszköz-menü).
5. Dugd be a második pendrive-ot, nyiss terminált, és futtasd:
   ```bash
   cd /media/user/*/        # a pendrive mappája (fájlkezelőben is megnézheted)
   sudo bash hw-felmeres.sh
   ```
6. A létrejött `hw-jelentes-….txt` fájl tartalmát illeszd be a beszélgetésbe.

A szkript semmit nem ír a gép lemezére, csak adatokat olvas ki.
