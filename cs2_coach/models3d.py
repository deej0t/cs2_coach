"""Spielermodelle, Waffen und Animationen fuer die 3D-Ansicht der Schluesselmomente.

Quelle: pak01 des CS2-Servers, mit Source2Viewer-CLI als glb exportiert
(docker/unraid/maps3d-export.sh). Je Seite ein Agent (CT: SAS, T: Phoenix),
alle Waffenmodelle und je Waffenklasse (Gewehr, Pistole, Messer) die
Bewegungs-Clips Stehen/Ducken/Laufen in vier Richtungen. Die Clips tragen
Knochennamen wie die Agenten-Skelette - three.js spielt sie per Name auf
jedem Agenten ab.

``shrink`` bettet nur die Farbtextur ein (verkleinert), wirft Normal-/AO-/
Metall-Texturen weg und laesst Skelett und Animation unangetastet.
Ausgabe: ``<ziel>/models/<name>.glb.gz`` plus ``manifest.json``.
"""

from __future__ import annotations

import gzip
import io
import json
import struct
from pathlib import Path

AGENTS = {"ct": "agents/models/ctm_sas/ctm_sas", "t": "agents/models/tm_phoenix/tm_phoenix"}

# Demo-Waffenname (active_weapon_name ohne "weapon_", klein) -> Modellpfad im VPK
WEAPONS = {
    "ak47": "weapons/models/ak47/weapon_rif_ak47", "aug": "weapons/models/aug/weapon_rif_aug",
    "awp": "weapons/models/awp/weapon_snip_awp", "bizon": "weapons/models/bizon/weapon_smg_bizon",
    "c4": "weapons/models/c4/weapon_c4", "cz75a": "weapons/models/cz75a/weapon_pist_cz75a",
    "deagle": "weapons/models/deagle/weapon_pist_deagle", "elite": "weapons/models/elite/weapon_pist_elite",
    "famas": "weapons/models/famas/weapon_rif_famas", "fiveseven": "weapons/models/fiveseven/weapon_pist_fiveseven",
    "g3sg1": "weapons/models/g3sg1/weapon_snip_g3sg1", "galilar": "weapons/models/galilar/weapon_rif_galilar",
    "glock": "weapons/models/glock18/weapon_pist_glock18", "hkp2000": "weapons/models/hkp2000/weapon_pist_hkp2000",
    "m249": "weapons/models/m249/weapon_mach_m249", "m4a1_silencer": "weapons/models/m4a1_silencer/weapon_rif_m4a1_silencer",
    "m4a1": "weapons/models/m4a4/weapon_rif_m4a4", "mac10": "weapons/models/mac10/weapon_smg_mac10",
    "mp5sd": "weapons/models/mp5sd/weapon_smg_mp5sd", "mp7": "weapons/models/mp7/weapon_smg_mp7",
    "mp9": "weapons/models/mp9/weapon_smg_mp9", "negev": "weapons/models/negev/weapon_mach_negev",
    "nova": "weapons/models/nova/weapon_shot_nova", "p250": "weapons/models/p250/weapon_pist_p250",
    "p90": "weapons/models/p90/weapon_smg_p90", "revolver": "weapons/models/revolver/weapon_pist_revolver",
    "sawedoff": "weapons/models/sawedoff/weapon_shot_sawedoff", "scar20": "weapons/models/scar20/weapon_snip_scar20",
    "sg556": "weapons/models/sg556/weapon_rif_sg556", "ssg08": "weapons/models/ssg08/weapon_snip_ssg08",
    "taser": "weapons/models/taser/weapon_pist_taser", "tec9": "weapons/models/tec9/weapon_pist_tec9",
    "ump45": "weapons/models/ump45/weapon_smg_ump45", "usp_silencer": "weapons/models/usp_silencer/weapon_pist_usp_silencer",
    "xm1014": "weapons/models/xm1014/weapon_shot_xm1014", "mag7": "weapons/models/mag7/weapon_shot_mag7",
    "knife_ct": "weapons/models/knife/knife_default_ct/weapon_knife_default_ct",
    "knife_t": "weapons/models/knife/knife_default_t/weapon_knife_default_t",
    "flashbang": "weapons/models/grenade/flashbang/weapon_flashbang",
    "hegrenade": "weapons/models/grenade/hegrenade/weapon_hegrenade",
    "smokegrenade": "weapons/models/grenade/smokegrenade/weapon_smokegrenade",
    "molotov": "weapons/models/grenade/molotov/weapon_molotov",
    "incgrenade": "weapons/models/grenade/incendiary/weapon_incendiarygrenade",
    "decoy": "weapons/models/grenade/decoy/weapon_decoy",
}
PISTOLS = {"cz75a", "deagle", "elite", "fiveseven", "glock", "hkp2000", "p250", "revolver", "taser", "tec9", "usp_silencer"}
# Gang in 8 Richtungen (run = rennen, walk = Shift-Gehen, crouch = geduckt) plus In-der-Luft-Haltungen
DIRS8 = ("n", "ne", "e", "se", "s", "sw", "w", "nw")
MOVES = (("idle", "idle_crouch") + tuple(f"{g}_{d}" for g in ("run", "walk", "crouch") for d in DIRS8)
         + ("inair_stand", "inair_n", "inair_s", "inair_e", "inair_w"))
CLASSES = ("rifle", "pistol", "knife")

# Namen, die die Demo anders schreibt als die Modelle
ALIASES = {"m4a4": "m4a1", "usp": "usp_silencer", "usps": "usp_silencer", "p2000": "hkp2000", "glock18": "glock",
           "galil": "galilar", "galil_ar": "galilar", "dualies": "elite", "dual_berettas": "elite",
           "zeus": "taser", "zeus_x27": "taser", "incendiary": "incgrenade", "incendiary_grenade": "incgrenade",
           "smoke": "smokegrenade", "smoke_grenade": "smokegrenade", "he": "hegrenade",
           "high_explosive_grenade": "hegrenade", "decoy_grenade": "decoy", "c4_explosive": "c4",
           "desert_eagle": "deagle", "cz75auto": "cz75a", "r8_revolver": "revolver", "m4a1s": "m4a1_silencer",
           "sg_553": "sg556", "sg553": "sg556", "ssg_08": "ssg08", "ppbizon": "bizon", "pp_bizon": "bizon",
           "mag7": "mag7", "sawed_off": "sawedoff"}


# Oberkoerper-Aktionen je Waffe: (Ordner unter animation/anims/world, Nachladen, geduckt, Ziehen, geduckt).
# Aus dem pak01-Verzeichnis erzeugt - die Dateinamen sind unregelmaessig (reload__crouch_mac10, draw_crouch_pistol).
ACTIONS = {
    "ak47": ("rifle/rifle_ak", "reload_ak", "reload_crouch_ak", "draw_ak", "draw_crouch_ak"),
    "aug": ("rifle/rifle_aug", "reload_aug", "reload_crouch_aug", "draw_aug", "draw_crouch_aug"),
    "awp": ("rifle/rifle_awp", "reload_awp", "reload_crouch_awp", "draw_awp", "draw_crouch_awp"),
    "bizon": ("rifle/rifle_bizon", "reload_bizon", "reload_crouch_bizon", "draw_bizon", "draw_crouch_bizon"),
    "cz75a": ("pistol/pistol_cz75a", "reload_cz75a", "reload_crouch_cz75a", "draw_cz75a", "draw_crouch_cz75a"),
    "deagle": ("pistol/pistol_deagle", "reload_deagle", "reload_crouch_deagle", "draw_deagle", "draw_crouch_deagle"),
    "elite": ("pistol/pistol_elite", "reload_elite", "reload_crouch_elite", "draw_elite", "draw_crouch_elite"),
    "famas": ("rifle/rifle_famas", "reload_famas", "reload_crouch_famas", "draw_famas", "draw_crouch_famas"),
    "fiveseven": ("pistol/pistol_fiveseven", "reload_fiveseven", "reload_crouch_fiveseven", "draw_fiveseven", "draw_crouch_fiveseven"),
    "g3sg1": ("rifle/rifle_g3sg1", "reload_g3sg1", "reload_crouch_g3sg1", "draw_g3sg1", "draw_crouch_g3sg1"),
    "galilar": ("rifle/rifle_galilar", "reload_galilar", "reload_crouch_galilar", "draw_galilar", "draw_crouch_galilar"),
    "glock": ("pistol/pistol_glock", "reload_glock", "reload_crouch_glock", "draw_glock", "draw_crouch_glock"),
    "hkp2000": ("pistol/pistol_hkp2000", "reload_hkp", "reload_crouch_hkp", "draw_hkp", "draw_crouch_hkp"),
    "m249": ("rifle/rifle_m249", "reload_m249", "reload_crouch_m249", "draw_m249", "draw_crouch_m249"),
    "m4a1": ("rifle/rifle_m4a4", "reload_m4a4", "reload_crouch_m4a4", "draw_m4a4", "draw_crouch_m4a4"),
    "m4a1_silencer": ("rifle/rifle_m4a1_silencer", "reload_m4a1s", "reload_crouch_m4a1s", "draw_m4a1s", "draw_crouch_m4a1s"),
    "mac10": ("rifle/rifle_mac10", "reload_mac10", "reload__crouch_mac10", "draw_mac10", "draw_crouch_mac10"),
    "mag7": ("rifle/rifle_mag7", "reload_mag7", "reload_crouch_mag7", "draw_mag7", "draw_crouch_mag7"),
    "mp5sd": ("rifle/rifle_mp5sd", "reload_mp5sd", "reload_crouch_mp5sd", "draw_mp5sd", "draw_crouch_mp5sd"),
    "mp7": ("rifle/rifle_mp7", "reload_mp7", "reload_crouch_mp7", "draw_mp7", "draw_crouch_mp7"),
    "mp9": ("rifle/rifle_mp9", "reload_mp9", "reload_crouch_mp9", "draw_mp9", "draw__crouch_mp9"),
    "negev": ("rifle/rifle_negev", "reload_negev", "reload_crouch_negev", "draw_negev", "draw_crouch_negev"),
    "nova": ("rifle/rifle_nova", "reload_nova", "reload_crouch_nova", "draw_nova", "draw_crouch_nova"),
    "p250": ("pistol/pistol_p250", "reload_p250", "reload_crouch_p250", "draw_p250", "draw_crouch_p250"),
    "p90": ("rifle/rifle_p90", "reload_p90", "reload_crouch_p90", "draw_p90", "draw_crouch_p90"),
    "revolver": ("pistol/pistol_revolver", "reload_revolver", "reload_crouch_revolver", "draw_revolver", "draw_crouch_revolver"),
    "sawedoff": ("rifle/rifle_sawedoff", "reload_sawedoff", "reload_crouch_sawedoff", "draw_sawedoff", "draw_crouch_sawedoff"),
    "scar20": ("rifle/rifle_scar", "reload_scar20", "reload_crouch_scar20", "draw_scar20", "draw_crouch_scar20"),
    "sg556": ("rifle/rifle_sg556", "reload_sg556", "reload_crouch_sg556", "draw_sg556", "draw_crouch_sg556"),
    "ssg08": ("rifle/rifle_ssg08", "reload_ssg08", "reload_crouch_ssg08", "draw_ssg08", "draw_crouch_ssg08"),
    "taser": ("pistol/pistol_taser", None, None, "draw_taser", "draw_crouch_taser"),
    "tec9": ("pistol/pistol_tec9", "reload_tec9", "reload_crouch_tec9", "draw_tec9", "draw_crouch_tec9"),
    "ump45": ("rifle/rifle_ump45", "reload_ump45", "reload_crouch_ump45", "draw_ump45", "draw_crouch_ump45"),
    "usp_silencer": ("pistol/pistol_usp", "reload_usp", "reload_crouch_usp", "draw_usp", "draw_crouch_pistol"),
    "xm1014": ("rifle/rifle_xm1014", "reload_xm1014", "reload_crouch_xm1014", "draw_xm1014", "draw_crouch_xm1014"),
}
# Granaten und C4: eigene Halte-/Wurf-/Lege-Haltungen (Oberkoerper; die Beine laufen mit den Messer-Clips)
EXTRA_CLIPS = {
    "nade_idle": "grenade/_default_grenade/idle_grenade", "nade_idle_crouch": "grenade/_default_grenade/idle_crouch_grenade",
    "nade_draw": "grenade/_default_grenade/draw_grenade", "nade_draw_crouch": "grenade/_default_grenade/draw_crouch_grenade",
    "nade_pullpin": "grenade/_default_grenade/pullpin_grenade", "nade_pullpin_crouch": "grenade/_default_grenade/pullpin_crouch_grenade",
    "nade_throw": "grenade/_default_grenade/throw_overhand_grenade", "nade_throw_crouch": "grenade/_default_grenade/crouch_throw_far_grenade",
    "c4_idle": "equipment/c4/idle_c4", "c4_idle_crouch": "equipment/c4/idle_crouch_c4",
    "c4_draw": "equipment/c4/draw_c4", "c4_draw_crouch": "equipment/c4/draw_crouch_c4",
    "c4_plant": "equipment/c4/planting", "c4_plant_crouch": "equipment/c4/planting_crouch",
}
# Ego-Haltungen aus den Viewmodel-Animationen (Messer/Granate/C4 - deren Welt-Haltung laesst den Arm haengen)
VIEW_CLIPS = {"vm_knife": "knife/_default_knife/idle_knife", "vm_nade": "grenade/_default_grenade/idle_grenade",
              "vm_c4": "equipment/c4/idle_c4"}
# Ego-Haltung je Waffe (Viewmodel-Idle aus pak01; USP-S/M4A1-S haben keinen eigenen -> Klassen-Standard vm_pistol/vm_rifle)
VIEW_CLIPS.update({
    "vm_ak47": "rifle/rifle_ak/idle_ak",
    "vm_aug": "rifle/rifle_aug/idle_aug",
    "vm_awp": "rifle/rifle_awp/idle_awp",
    "vm_bizon": "rifle/rifle_bizon/idle_bizon",
    "vm_cz75a": "pistol/pistol_cz75a/idle_cz75a",
    "vm_deagle": "pistol/pistol_deagle/idle_deagle",
    "vm_elite": "pistol/pistol_elite/idle_elite",
    "vm_famas": "rifle/rifle_famas/idle_famas",
    "vm_fiveseven": "pistol/pistol_fiveseven/idle_fiveseven",
    "vm_g3sg1": "rifle/rifle_g3sg1/idle1_g3sg1",
    "vm_galilar": "rifle/rifle_galilar/idle_galilar",
    "vm_glock": "pistol/pistol_glock18/idle_glock",
    "vm_hkp2000": "pistol/pistol_hkp2000/idle_hkp",
    "vm_m249": "rifle/rifle_m249/idle1_m249",
    "vm_m4a1": "rifle/rifle_m4a4/idle_m4a4",
    "vm_mac10": "rifle/rifle_mac10/idle_mac10",
    "vm_mag7": "rifle/rifle_mag7/idle_mag7",
    "vm_mp5sd": "rifle/rifle_mp5sd/idle_mp5sd",
    "vm_mp7": "rifle/rifle_mp7/idle_mp7",
    "vm_mp9": "rifle/rifle_mp9/idle_mp9",
    "vm_negev": "rifle/rifle_negev/idle_negev",
    "vm_nova": "rifle/rifle_nova/idle_nova",
    "vm_p250": "pistol/pistol_p250/idle_p250",
    "vm_p90": "rifle/rifle_p90/idle_p90",
    "vm_pistol": "pistol/_default_pistol/idle_pistol",
    "vm_revolver": "pistol/pistol_revolver/idle_revolver",
    "vm_rifle": "rifle/_default_rifle/idle_rifle",
    "vm_sawedoff": "rifle/rifle_sawedoff/idle_sawedoff",
    "vm_scar20": "rifle/rifle_scar20/idle_scar20",
    "vm_sg556": "rifle/rifle_sg556/idle_sg556",
    "vm_ssg08": "rifle/rifle_ssg08/idle_ssg08",
    "vm_taser": "pistol/pistol_taser/idle_taser",
    "vm_tec9": "pistol/pistol_tec9/idle_tec9",
    "vm_ump45": "rifle/rifle_ump45/idle_ump45",
    "vm_xm1014": "rifle/rifle_xm1014/idle_xm1014",
})


def clip_paths() -> dict[str, str]:
    """Clip-Name (z. B. ``rifle_run_n``, ``act_ak47_reload``) -> Pfad im VPK (ohne _c-Endung)."""
    base = "animation/anims/world/"
    out = {f"{c}_{m}": f"{base}{c}/_default_{c}/{m}_{c}.vnmclip" for c in CLASSES for m in MOVES}
    for key, (folder, *names) in ACTIONS.items():
        for kind, name in zip(("reload", "reload_crouch", "draw", "draw_crouch"), names):
            if name:
                out[f"act_{key}_{kind}"] = f"{base}{folder}/{name}.vnmclip"
    out.update({k: f"{base}{v}.vnmclip" for k, v in EXTRA_CLIPS.items()})
    out.update({k: f"animation/anims/viewmodel/{v}.vnmclip" for k, v in VIEW_CLIPS.items()})
    return out


def weapon_key(name: str | None) -> str | None:
    """Demo-Waffenname -> Schluessel in WEAPONS (oder None)."""
    if not name:
        return None
    n = str(name).lower().removeprefix("weapon_").replace(" ", "_").replace("-", "")
    n = ALIASES.get(n, n)
    if any(k in n for k in ("knife", "bayonet", "karambit", "dagger")):
        return "knife"      # Seite entscheidet der Browser (knife_ct / knife_t)
    return n if n in WEAPONS else None


def weapon_class(key: str | None) -> str:
    """Animationsklasse fuer eine Waffe."""
    if key in PISTOLS:
        return "pistol"
    if key and (key.startswith("knife") or key in ("c4", "flashbang", "hegrenade", "smokegrenade",
                                                    "molotov", "incgrenade", "decoy")):
        return "knife"
    return "rifle"


# HUD-Symbole aus dem Spiel (Vektorgrafik): alle Waffen/Ausruestung plus diese HUD-Teile
ICON_DIR = "panorama/images/icons/equipment/"
HUD_ICONS = ("health_cross", "armor", "armor_helmet", "ammo_reserve_magazine", "deathnotice/icon_headshot",
             "deathnotice/blind_kill", "deathnotice/smoke_kill", "deathnotice/noscope", "deathnotice/inairkill")


def export_list() -> list[str]:
    """Alle VPK-Pfade (mit _c, Ordner als Praefix), die der Export braucht - fuer das Unraid-Skript."""
    out = [p + ".vmdl_c" for p in AGENTS.values()] + [p + ".vmdl_c" for p in WEAPONS.values()]
    out += [ICON_DIR] + [f"panorama/images/hud/{n}.vsvg_c" for n in HUD_ICONS]
    return out + [p + "_c" for p in clip_paths().values()]


def collect_icons(src: Path) -> dict[str, str]:
    """SVG-Texte: Ausruestung unter ihrem Namen (``ak47``), HUD-Teile als ``hud_<name>``."""
    icons = {}
    for f in sorted((Path(src) / ICON_DIR).glob("*.svg")):
        icons[f.stem] = f.read_text(encoding="utf-8", errors="replace")
    for n in HUD_ICONS:
        f = Path(src) / "panorama/images/hud" / f"{n}.svg"
        if f.exists():
            icons["hud_" + n.split("/")[-1]] = f.read_text(encoding="utf-8", errors="replace")
    return icons


def _read_glb(path: Path):
    raw = Path(path).read_bytes()
    jlen = struct.unpack("<I", raw[12:16])[0]
    doc = json.loads(raw[20:20 + jlen])
    return doc, raw[20 + jlen + 8:] if len(raw) > 20 + jlen else b""


def _write_glb(doc: dict, binary: bytes) -> bytes:
    binary += b"\0" * ((-len(binary)) % 4)
    doc["buffers"] = [{"byteLength": len(binary)}] if binary else []
    js = json.dumps(doc, separators=(",", ":")).encode()
    js += b" " * ((-len(js)) % 4)
    return (struct.pack("<III", 0x46546C67, 2, 12 + 8 + len(js) + (8 + len(binary) if binary else 0))
            + struct.pack("<II", len(js), 0x4E4F534A) + js
            + (struct.pack("<II", len(binary), 0x004E4942) + binary if binary else b""))


def shrink(glb: Path, tex_size: int = 512, drop_meshes: bool = False) -> bytes:
    """glb mit externen Texturen -> eigenstaendiges glb, nur Farbtexturen, verkleinert.

    ``drop_meshes``: fuer Animations-Clips - nur Knoten, Skin und Animation bleiben.
    """
    from PIL import Image
    doc, binary = _read_glb(glb)
    src = Path(glb).parent
    bin_out = bytearray(binary)
    if drop_meshes:
        for n in doc.get("nodes", []):
            n.pop("mesh", None)
            n.pop("skin", None)
        for k in ("meshes", "materials", "textures", "images", "samplers", "skins"):
            doc.pop(k, None)
        return _write_glb(doc, bytes(bin_out))
    used = set()
    for m in doc.get("materials", []):
        pbr = m.get("pbrMetallicRoughness") or {}
        for k in ("normalTexture", "occlusionTexture", "emissiveTexture"):
            m.pop(k, None)
        pbr.pop("metallicRoughnessTexture", None)
        pbr["metallicFactor"] = 0
        pbr["roughnessFactor"] = 1
        if "baseColorTexture" in pbr:
            used.add(doc["textures"][pbr["baseColorTexture"]["index"]]["source"])
    for i, img in enumerate(doc.get("images", [])):
        uri = img.pop("uri", None)
        data, mime = b"", "image/png"
        if i in used and uri and (src / uri).exists():
            im = Image.open(src / uri)
            im.thumbnail((tex_size, tex_size), Image.LANCZOS)
            buf = io.BytesIO()
            if im.mode in ("RGBA", "LA") and im.getchannel("A").getextrema()[0] < 250:
                im.convert("RGBA").save(buf, "PNG", optimize=True)
            else:
                im.convert("RGB").save(buf, "JPEG", quality=82)
                mime = "image/jpeg"
            data = buf.getvalue()
        else:   # ungenutzt: 1x1-Pixel statt der Datei
            Image.new("RGB", (1, 1), (128, 128, 128)).save(buf := io.BytesIO(), "PNG")
            data = buf.getvalue()
        while len(bin_out) % 4:
            bin_out.append(0)
        doc.setdefault("bufferViews", []).append({"buffer": 0, "byteOffset": len(bin_out), "byteLength": len(data)})
        bin_out.extend(data)
        img["bufferView"] = len(doc["bufferViews"]) - 1
        img["mimeType"] = mime
    return _write_glb(doc, bytes(bin_out))


def convert_all(src: Path, dst: Path, tex_size: int = 512) -> dict:
    """Export-Ordner (VPK-Pfade als Unterordner) -> ``dst/models/*.glb.gz`` + ``dst/models/manifest.json``."""
    src, out_dir = Path(src), Path(dst) / "models"
    out_dir.mkdir(parents=True, exist_ok=True)
    manifest = {"agents": {}, "weapons": {}, "clips": {}}

    def one(kind: str, key: str, path: str, **kw):
        glb = src / (path + ".glb")
        if not glb.exists():
            return
        name = f"{kind}_{key}.glb.gz"
        (out_dir / name).write_bytes(gzip.compress(shrink(glb, tex_size, **kw), 6))
        manifest[kind + "s"][key] = name
    for side, path in AGENTS.items():
        one("agent", side, path)
    for key, path in WEAPONS.items():
        one("weapon", key, path, )
    for key, path in clip_paths().items():
        one("clip", key, path.removesuffix(".vnmclip"), drop_meshes=True)
    icons = collect_icons(src)
    if icons:
        (out_dir / "icons.json").write_text(json.dumps(icons, separators=(",", ":")), encoding="utf-8")
        manifest["icons"] = "icons.json"
    (out_dir / "manifest.json").write_text(json.dumps(manifest, indent=1), encoding="utf-8")
    return manifest


def models_dir(cfg: dict, config_path: Path) -> Path:
    from .map3d import geo_dir
    return geo_dir(cfg, config_path) / "models"


def main(argv: list[str] | None = None) -> None:
    """``python -m cs2_coach.models3d <export-ordner> <ziel-ordner> [textur-px]`` oder ``--list``."""
    import sys
    args = argv if argv is not None else sys.argv[1:]
    if args and args[0] == "--list":
        print("\n".join(export_list()))
        return
    m = convert_all(Path(args[0]), Path(args[1]), int(args[2]) if len(args) > 2 else 512)
    print(f"{len(m['agents'])} Agenten, {len(m['weapons'])} Waffen, {len(m['clips'])} Clips")


if __name__ == "__main__":
    main()
