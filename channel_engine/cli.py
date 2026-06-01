"""CLI para gestionar canales del Channel Engine.

Uso:
    python -m channel_engine.cli list
    python -m channel_engine.cli show qroo_noticias
    python -m channel_engine.cli validate qroo_noticias
    python -m channel_engine.cli new mi_canal        # crea YAML de plantilla
"""
from __future__ import annotations

import sys
from pathlib import Path

CHANNELS_DIR = Path(__file__).resolve().parent.parent / "channels"

YAML_TEMPLATE = """\
# Canal — {display_name}
# Creado con: python -m channel_engine.cli new {channel_id}

channel_id: {channel_id}
display_name: "{display_name}"
tagline: "Tu tagline aquí"
region: "México"
niche: noticias  # noticias | deportes | entretenimiento | tecnologia | finanzas
language: es-MX

template: tv_regional  # tv_regional | nowthis_motion_graphics | creator_niche

anchor:
  id: compa_caribe  # compa_caribe | cuauh_banqueta | don_polibruh | dona_chispas
  name: "Nombre del Ancla"
  portrait_path: anchor_portraits/compa_caribe.jpg
  voice_provider: minimax  # minimax | elevenlabs | cartesia
  voice_id: "Calm_Woman"
  tts_model: minimax_hd
  closing_phrase: "Hasta la próxima."
  gender: male  # male | female

brand:
  primary_color: "#1B4332"
  secondary_color: "#FFFFFF"
  accent_color: "#E8250D"
  logo_path: assets/logo.png
  visual_style: caricature  # caricature | documentary | comic_book | retro_noir | loonytunes
  bg_music_path: null

news:
  sources:
    - type: google_news
      query: "tu query de noticias"
      source_country: MX
      label: "Google News"
    - type: reddit
      subreddit: mexico
      label: "Reddit r/mexico"
  min_score: 60
  keywords_boost:
    - palabra_clave_1
    - palabra_clave_2

pipeline:
  scenes: 6
  duration_target_s: 60
  narrative_mode: anchor_camera  # anchor_camera | voiceover_only | hybrid_storytelling
  video_model: seedance-1-pro
  image_model: flux-pro
  pexels_first: true

features:
  lip_sync: false
  vertical: true
  subtitles: true
  music: false
  political_filter: true

export:
  lufs_target: -14
  true_peak_dbtp: -1.0
  formats:
    - mp4_1080p
  max_per_video_usd: 2.00
"""


def cmd_list() -> None:
    from channel_engine.config import list_channels, load_channel
    ids = list_channels()
    if not ids:
        print("No hay canales en channels/")
        return
    print(f"\n{'ID':<25} {'Nombre':<30} {'Nicho':<15} {'Template'}")
    print("-" * 85)
    for cid in ids:
        try:
            ch = load_channel(cid)
            print(f"{cid:<25} {ch.display_name:<30} {ch.niche:<15} {ch.template}")
        except Exception as e:
            print(f"{cid:<25} ❌ Error: {e}")
    print()


def cmd_show(channel_id: str) -> None:
    from channel_engine.config import load_channel
    try:
        ch = load_channel(channel_id)
    except FileNotFoundError as e:
        print(f"❌ {e}")
        sys.exit(1)

    print(f"\n{'='*60}")
    print(f"  {ch.display_name}  [{ch.channel_id}]")
    print(f"  {ch.tagline}")
    print(f"{'='*60}")
    print(f"  Región:     {ch.region}")
    print(f"  Nicho:      {ch.niche}")
    print(f"  Template:   {ch.template}")
    print(f"  Ancla:      {ch.anchor.name} ({ch.anchor.id})")
    print(f"  Voz:        {ch.anchor.voice_provider} / {ch.anchor.tts_model}")
    print(f"  Estilo:     {ch.brand.visual_style}")
    print(f"  Modo:       {ch.pipeline.narrative_mode}")
    print(f"  Escenas:    {ch.pipeline.scenes}")
    print(f"  Vertical:   {ch.features.vertical}")
    print(f"  Lip-sync:   {ch.features.lip_sync}")
    print(f"  Budget:     ${ch.export.max_per_video_usd:.2f}/video")
    print(f"  LUFS:       {ch.export.lufs_target}")
    print(f"\n  Fuentes RSS:")
    for label, url in ch.get_rss_feeds():
        print(f"    - {label}: {url[:60]}")
    print(f"\n  Keywords boost: {ch.get_keywords_boost()[:5]}")
    print()


def cmd_validate(channel_id: str) -> None:
    from channel_engine.config import load_channel
    print(f"Validando '{channel_id}'...")
    try:
        ch = load_channel(channel_id)
        print(f"✅ YAML válido — {ch.display_name}")
        # Validaciones adicionales
        warnings = []
        if not (CHANNELS_DIR.parent / ch.brand.logo_path).exists():
            warnings.append(f"⚠️  logo_path no encontrado: {ch.brand.logo_path}")
        if ch.anchor.portrait_path:
            if not (CHANNELS_DIR.parent / ch.anchor.portrait_path).exists():
                warnings.append(f"⚠️  portrait_path no encontrado: {ch.anchor.portrait_path}")
        if not ch.get_news_sources():
            warnings.append("⚠️  Sin fuentes de noticias definidas")
        if warnings:
            for w in warnings:
                print(f"  {w}")
        else:
            print("  Sin advertencias.")
    except Exception as e:
        print(f"❌ Error de validación: {e}")
        sys.exit(1)


def cmd_new(channel_id: str) -> None:
    path = CHANNELS_DIR / f"{channel_id}.yaml"
    if path.exists():
        print(f"❌ Ya existe channels/{channel_id}.yaml")
        sys.exit(1)
    display_name = channel_id.replace("_", " ").title()
    content = YAML_TEMPLATE.format(channel_id=channel_id, display_name=display_name)
    path.write_text(content, encoding="utf-8")
    print(f"✅ Creado: channels/{channel_id}.yaml")
    print(f"   Edita el archivo y luego valida con:")
    print(f"   python -m channel_engine.cli validate {channel_id}")


def main() -> None:
    args = sys.argv[1:]
    if not args:
        print("Uso: python -m channel_engine.cli [list|show|validate|new] [channel_id]")
        sys.exit(0)

    cmd = args[0]
    if cmd == "list":
        cmd_list()
    elif cmd == "show" and len(args) > 1:
        cmd_show(args[1])
    elif cmd == "validate" and len(args) > 1:
        cmd_validate(args[1])
    elif cmd == "new" and len(args) > 1:
        cmd_new(args[1])
    else:
        print(f"Comando no reconocido: {' '.join(args)}")
        print("Uso: python -m channel_engine.cli [list|show|validate|new] [channel_id]")
        sys.exit(1)


if __name__ == "__main__":
    main()
