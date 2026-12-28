#!/usr/bin/env python3
"""Analizador MP4 -> JSON, fotograma a fotograma.

Le pasas un vídeo (MP4 o cualquier formato que lea FFmpeg) y genera un JSON con:
  - Metadatos del vídeo (códec, resolución, FPS, duración, audio...).
  - Un análisis de CADA fotograma: tiempo, color medio, colores dominantes,
    luminancia, contraste, saturación, nitidez, cambio respecto al fotograma
    anterior, detección de cambio de escena, fotograma negro/blanco y hash
    perceptual (dHash) para comparar fotogramas entre sí.
  - Un resumen: escenas detectadas con sus tiempos, fotogramas negros,
    movimiento medio, fotograma con más movimiento, etc.

Uso:
    python3 analizar_mp4.py video.mp4
    python3 analizar_mp4.py video.mp4 -o analisis.json
    python3 analizar_mp4.py video.mp4 --cada 30        # 1 de cada 30 fotogramas
    python3 analizar_mp4.py video.mp4 --ancho 0        # analizar a resolución completa

Requisitos: Python 3.10+, numpy, y ffmpeg/ffprobe en el PATH.
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
from fractions import Fraction
from pathlib import Path
from typing import Any

import numpy as np

VERSION = "1.0.0"


# --------------------------------------------------------------------------- #
# Metadatos con ffprobe
# --------------------------------------------------------------------------- #
def _fraccion(valor: str | None) -> float | None:
    """Convierte '30000/1001' en 29.97; devuelve None si no se puede."""
    if not valor:
        return None
    try:
        frac = Fraction(valor)
    except (ValueError, ZeroDivisionError):
        return None
    return float(frac) if frac.denominator != 0 else None


def _entero(valor: Any) -> int | None:
    try:
        return int(valor)
    except (TypeError, ValueError):
        return None


def _decimal(valor: Any) -> float | None:
    try:
        return float(valor)
    except (TypeError, ValueError):
        return None


def obtener_metadatos(ruta: Path) -> dict[str, Any]:
    """Lee los metadatos del contenedor y sus pistas con ffprobe."""
    comando = [
        "ffprobe", "-v", "quiet",
        "-print_format", "json",
        "-show_format", "-show_streams",
        str(ruta),
    ]
    resultado = subprocess.run(comando, capture_output=True, text=True)
    if resultado.returncode != 0:
        raise RuntimeError(f"ffprobe no pudo leer el archivo: {resultado.stderr.strip()}")
    datos = json.loads(resultado.stdout)

    pistas = datos.get("streams", [])
    video = next((p for p in pistas if p.get("codec_type") == "video"), None)
    if video is None:
        raise RuntimeError("El archivo no contiene ninguna pista de vídeo.")

    formato = datos.get("format", {})
    fps = _fraccion(video.get("avg_frame_rate")) or _fraccion(video.get("r_frame_rate"))
    duracion = _decimal(video.get("duration")) or _decimal(formato.get("duration"))

    audios = [
        {
            "codec": p.get("codec_name"),
            "canales": p.get("channels"),
            "frecuencia_muestreo_hz": _entero(p.get("sample_rate")),
            "bitrate_bps": _entero(p.get("bit_rate")),
            "idioma": (p.get("tags") or {}).get("language"),
        }
        for p in pistas
        if p.get("codec_type") == "audio"
    ]

    return {
        "archivo": ruta.name,
        "ruta": str(ruta.resolve()),
        "tamano_bytes": _entero(formato.get("size")) or ruta.stat().st_size,
        "formato": formato.get("format_name"),
        "duracion_s": round(duracion, 3) if duracion else None,
        "bitrate_total_bps": _entero(formato.get("bit_rate")),
        "video": {
            "codec": video.get("codec_name"),
            "ancho": video.get("width"),
            "alto": video.get("height"),
            "fps": round(fps, 3) if fps else None,
            "fotogramas_totales": _entero(video.get("nb_frames")),
            "bitrate_bps": _entero(video.get("bit_rate")),
            "formato_pixel": video.get("pix_fmt"),
            "espacio_color": video.get("color_space"),
        },
        "audio": audios,
    }


# --------------------------------------------------------------------------- #
# Análisis de un fotograma
# --------------------------------------------------------------------------- #
def _hex_color(r: float, g: float, b: float) -> str:
    return "#{:02X}{:02X}{:02X}".format(
        max(0, min(255, round(r))),
        max(0, min(255, round(g))),
        max(0, min(255, round(b))),
    )


def _colores_dominantes(fotograma: np.ndarray, cuantos: int = 3) -> list[dict[str, Any]]:
    """Colores más frecuentes cuantizando cada canal a 4 bits (4096 cubos)."""
    pixeles = fotograma.reshape(-1, 3).astype(np.int32)
    cubos = (pixeles[:, 0] >> 4) << 8 | (pixeles[:, 1] >> 4) << 4 | (pixeles[:, 2] >> 4)
    cuentas = np.bincount(cubos, minlength=4096)
    mejores = np.argsort(cuentas)[::-1][:cuantos]
    total = pixeles.shape[0]
    dominantes = []
    for cubo in mejores:
        if cuentas[cubo] == 0:
            continue
        # Centro del cubo de color (valor representativo).
        r = ((cubo >> 8) & 0xF) * 16 + 8
        g = ((cubo >> 4) & 0xF) * 16 + 8
        b = (cubo & 0xF) * 16 + 8
        dominantes.append(
            {
                "hex": _hex_color(r, g, b),
                "rgb": [int(r), int(g), int(b)],
                "porcentaje": round(100.0 * cuentas[cubo] / total, 2),
            }
        )
    return dominantes


def _hash_perceptual(gris: np.ndarray) -> str:
    """dHash de 64 bits: reduce a 9x8 y compara píxeles vecinos en horizontal.

    Dos fotogramas parecidos tienen hashes parecidos (pocos bits distintos),
    así que sirve para detectar duplicados o fotogramas casi idénticos.
    """
    alto, ancho = gris.shape
    # Promedio por bloques para bajar a 9 columnas x 8 filas sin librerías extra.
    filas = np.linspace(0, alto, 9).astype(int)
    columnas = np.linspace(0, ancho, 10).astype(int)
    reducido = np.zeros((8, 9), dtype=np.float64)
    for i in range(8):
        for j in range(9):
            bloque = gris[filas[i]:filas[i + 1], columnas[j]:columnas[j + 1]]
            reducido[i, j] = bloque.mean() if bloque.size else 0.0
    bits = reducido[:, :-1] > reducido[:, 1:]
    valor = 0
    for bit in bits.flatten():
        valor = (valor << 1) | int(bit)
    return f"{valor:016x}"


def analizar_fotograma(
    fotograma: np.ndarray,
    anterior: np.ndarray | None,
) -> dict[str, Any]:
    """Calcula todas las métricas de un fotograma RGB (alto x ancho x 3)."""
    flotante = fotograma.astype(np.float64)
    # Luminancia Rec. 709.
    gris = 0.2126 * flotante[:, :, 0] + 0.7152 * flotante[:, :, 1] + 0.0722 * flotante[:, :, 2]

    media_r, media_g, media_b = (float(flotante[:, :, c].mean()) for c in range(3))
    luminancia_media = float(gris.mean())

    # Saturación aproximada: diferencia entre canal máximo y mínimo por píxel.
    saturacion = float((flotante.max(axis=2) - flotante.min(axis=2)).mean() / 255.0)

    # Nitidez: magnitud media del gradiente (más alto = más detalle/bordes).
    grad_x = np.abs(np.diff(gris, axis=1)).mean() if gris.shape[1] > 1 else 0.0
    grad_y = np.abs(np.diff(gris, axis=0)).mean() if gris.shape[0] > 1 else 0.0
    nitidez = float((grad_x + grad_y) / 2.0)

    if anterior is not None and anterior.shape == fotograma.shape:
        diferencia = np.abs(flotante - anterior.astype(np.float64))
        cambio = float(diferencia.mean())
        pixeles_cambiados = float((diferencia.max(axis=2) > 25).mean() * 100.0)
    else:
        cambio = None
        pixeles_cambiados = None

    return {
        "color_medio": {
            "rgb": [round(media_r, 1), round(media_g, 1), round(media_b, 1)],
            "hex": _hex_color(media_r, media_g, media_b),
        },
        "colores_dominantes": _colores_dominantes(fotograma),
        "luminancia_media": round(luminancia_media, 2),          # 0 (negro) a 255 (blanco)
        "luminancia_minima": round(float(gris.min()), 2),
        "luminancia_maxima": round(float(gris.max()), 2),
        "contraste": round(float(gris.std()), 2),                # desviación típica
        "saturacion_media": round(saturacion, 4),                # 0 (gris) a 1
        "nitidez": round(nitidez, 3),
        "cambio_anterior": round(cambio, 3) if cambio is not None else None,
        "pixeles_cambiados_pct": (
            round(pixeles_cambiados, 2) if pixeles_cambiados is not None else None
        ),
        "es_negro": luminancia_media < 8.0,
        "es_blanco": luminancia_media > 247.0,
        "hash_perceptual": _hash_perceptual(gris),
    }


# --------------------------------------------------------------------------- #
# Decodificación y análisis completo
# --------------------------------------------------------------------------- #
def _formato_tiempo(segundos: float) -> str:
    horas = int(segundos // 3600)
    minutos = int((segundos % 3600) // 60)
    resto = segundos % 60
    return f"{horas:02d}:{minutos:02d}:{resto:06.3f}"


def analizar_video(
    ruta: Path,
    cada: int = 1,
    ancho_analisis: int = 320,
    umbral_escena: float = 18.0,
    max_fotogramas: int | None = None,
    progreso: bool = True,
) -> dict[str, Any]:
    """Analiza el vídeo fotograma a fotograma y devuelve el diccionario completo."""
    metadatos = obtener_metadatos(ruta)
    ancho_original = metadatos["video"]["ancho"]
    alto_original = metadatos["video"]["alto"]
    fps = metadatos["video"]["fps"]
    if not ancho_original or not alto_original:
        raise RuntimeError("No se pudo determinar la resolución del vídeo.")

    # Resolución a la que se analizan los fotogramas (reducir acelera mucho
    # y las métricas apenas cambian). Con ancho_analisis=0 se usa la original.
    if ancho_analisis and ancho_original > ancho_analisis:
        ancho = ancho_analisis
        alto = max(2, round(alto_original * ancho / ancho_original))
    else:
        ancho, alto = ancho_original, alto_original

    comando = ["ffmpeg", "-v", "quiet", "-i", str(ruta), "-map", "0:v:0"]
    if (ancho, alto) != (ancho_original, alto_original):
        comando += ["-vf", f"scale={ancho}:{alto}"]
    comando += ["-f", "rawvideo", "-pix_fmt", "rgb24", "-"]

    proceso = subprocess.Popen(comando, stdout=subprocess.PIPE)
    assert proceso.stdout is not None
    tamano_fotograma = ancho * alto * 3

    fotogramas: list[dict[str, Any]] = []
    anterior: np.ndarray | None = None
    escena_actual = 0
    numero = 0  # índice del fotograma en el vídeo original (0, 1, 2, ...)

    try:
        while True:
            datos = proceso.stdout.read(tamano_fotograma)
            if len(datos) < tamano_fotograma:
                break
            if numero % cada == 0:
                imagen = np.frombuffer(datos, dtype=np.uint8).reshape(alto, ancho, 3)
                metricas = analizar_fotograma(imagen, anterior)
                cambio = metricas["cambio_anterior"]
                es_nueva = anterior is None or (cambio is not None and cambio > umbral_escena)
                if es_nueva:
                    escena_actual += 1
                tiempo = numero / fps if fps else None
                fotogramas.append(
                    {
                        "fotograma": numero,
                        "tiempo_s": round(tiempo, 3) if tiempo is not None else None,
                        "tiempo": _formato_tiempo(tiempo) if tiempo is not None else None,
                        "escena": escena_actual,
                        "escena_nueva": es_nueva,
                        **metricas,
                    }
                )
                anterior = imagen.copy()
                if progreso and len(fotogramas) % 300 == 0:
                    print(f"  ... {len(fotogramas)} fotogramas analizados", file=sys.stderr)
                if max_fotogramas and len(fotogramas) >= max_fotogramas:
                    break
            numero += 1
    finally:
        proceso.stdout.close()
        proceso.wait()

    if not fotogramas:
        raise RuntimeError("No se pudo decodificar ningún fotograma del vídeo.")

    resumen = _resumir(fotogramas, fps)
    return {
        "analizador": {"nombre": "analizador-mp4-json", "version": VERSION},
        "metadatos": metadatos,
        "parametros": {
            "cada_n_fotogramas": cada,
            "resolucion_analisis": f"{ancho}x{alto}",
            "umbral_cambio_escena": umbral_escena,
            "nota_tiempos": (
                "tiempo_s = fotograma / fps; en vídeos con fps variable es aproximado."
            ),
        },
        "resumen": resumen,
        "fotogramas": fotogramas,
    }


def _resumir(fotogramas: list[dict[str, Any]], fps: float | None) -> dict[str, Any]:
    """Resumen global a partir de la lista de fotogramas analizados."""
    # Escenas: agrupar fotogramas consecutivos con el mismo número de escena.
    escenas: list[dict[str, Any]] = []
    for f in fotogramas:
        if not escenas or escenas[-1]["escena"] != f["escena"]:
            escenas.append(
                {
                    "escena": f["escena"],
                    "fotograma_inicio": f["fotograma"],
                    "tiempo_inicio_s": f["tiempo_s"],
                    "fotograma_fin": f["fotograma"],
                    "tiempo_fin_s": f["tiempo_s"],
                }
            )
        else:
            escenas[-1]["fotograma_fin"] = f["fotograma"]
            escenas[-1]["tiempo_fin_s"] = f["tiempo_s"]
    for escena in escenas:
        if escena["tiempo_inicio_s"] is not None and escena["tiempo_fin_s"] is not None:
            escena["duracion_s"] = round(
                escena["tiempo_fin_s"] - escena["tiempo_inicio_s"], 3
            )

    negros = [f for f in fotogramas if f["es_negro"]]
    cambios = [f["cambio_anterior"] for f in fotogramas if f["cambio_anterior"] is not None]
    mas_movido = max(
        (f for f in fotogramas if f["cambio_anterior"] is not None),
        key=lambda f: f["cambio_anterior"],
        default=None,
    )
    media_rgb = [
        round(float(np.mean([f["color_medio"]["rgb"][c] for f in fotogramas])), 1)
        for c in range(3)
    ]

    return {
        "fotogramas_analizados": len(fotogramas),
        "escenas_detectadas": len(escenas),
        "escenas": escenas,
        "fotogramas_negros": len(negros),
        "tiempos_fotogramas_negros_s": [f["tiempo_s"] for f in negros[:100]],
        "luminancia_media_global": round(
            float(np.mean([f["luminancia_media"] for f in fotogramas])), 2
        ),
        "color_medio_global": {"rgb": media_rgb, "hex": _hex_color(*media_rgb)},
        "movimiento_medio": round(float(np.mean(cambios)), 3) if cambios else None,
        "fotograma_mas_movido": (
            {
                "fotograma": mas_movido["fotograma"],
                "tiempo_s": mas_movido["tiempo_s"],
                "cambio": mas_movido["cambio_anterior"],
            }
            if mas_movido
            else None
        ),
    }


# --------------------------------------------------------------------------- #
# Línea de comandos
# --------------------------------------------------------------------------- #
def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Analiza un MP4 fotograma a fotograma y genera un JSON."
    )
    parser.add_argument("entrada", type=Path, help="Vídeo a analizar (MP4, MOV, MKV...)")
    parser.add_argument(
        "-o", "--salida", type=Path, default=None,
        help="Archivo JSON de salida (por defecto: <nombre>.analisis.json)",
    )
    parser.add_argument(
        "--cada", type=int, default=1, metavar="N",
        help="Analizar 1 de cada N fotogramas (por defecto: todos)",
    )
    parser.add_argument(
        "--ancho", type=int, default=320, metavar="PX",
        help="Ancho al que se reducen los fotogramas para analizarlos; "
             "0 = resolución original (por defecto: 320)",
    )
    parser.add_argument(
        "--umbral-escena", type=float, default=18.0, metavar="VALOR",
        help="Cambio medio (0-255) a partir del cual se considera escena nueva "
             "(por defecto: 18)",
    )
    parser.add_argument(
        "--max-fotogramas", type=int, default=None, metavar="N",
        help="Parar tras analizar N fotogramas",
    )
    parser.add_argument(
        "--compacto", action="store_true",
        help="JSON sin sangría (ocupa menos)",
    )
    args = parser.parse_args(argv)

    if args.cada < 1:
        parser.error("--cada debe ser 1 o más")
    if not args.entrada.is_file():
        print(f"Error: no existe el archivo {args.entrada}", file=sys.stderr)
        return 1
    for herramienta in ("ffmpeg", "ffprobe"):
        if shutil.which(herramienta) is None:
            print(f"Error: falta {herramienta} en el PATH", file=sys.stderr)
            return 1

    salida = args.salida or Path(f"{args.entrada.stem}.analisis.json")
    print(f"Analizando {args.entrada.name} fotograma a fotograma...", file=sys.stderr)
    try:
        resultado = analizar_video(
            args.entrada,
            cada=args.cada,
            ancho_analisis=args.ancho,
            umbral_escena=args.umbral_escena,
            max_fotogramas=args.max_fotogramas,
        )
    except RuntimeError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1

    with salida.open("w", encoding="utf-8") as archivo:
        json.dump(
            resultado,
            archivo,
            ensure_ascii=False,
            indent=None if args.compacto else 2,
        )
        archivo.write("\n")

    resumen = resultado["resumen"]
    print(f"JSON generado: {salida}")
    print(f"  Fotogramas analizados: {resumen['fotogramas_analizados']}")
    print(f"  Escenas detectadas:    {resumen['escenas_detectadas']}")
    print(f"  Fotogramas negros:     {resumen['fotogramas_negros']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
