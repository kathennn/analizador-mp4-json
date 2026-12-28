# Analizador MP4 → JSON

Software que le pasas un MP4 (o MOV, MKV, WebM... cualquier formato que lea
FFmpeg), lo analiza **fotograma a fotograma** y te genera un **JSON** con todo
lo que pasa en el vídeo, segundo a segundo y fotograma a fotograma.

**Sin IA**: no usa ningún modelo de inteligencia artificial, ni claves de API,
ni conexión a internet. Solo FFmpeg para decodificar y matemáticas
(estadística de color, luz y movimiento) sobre cada fotograma. Funciona sin
conexión, es determinista —el mismo vídeo siempre da el mismo JSON— y nadie
recibe tu vídeo.

## Qué analiza de cada fotograma

- Número de fotograma y su tiempo (`tiempo_s` y `tiempo` en formato `HH:MM:SS.mmm`)
- Color medio (RGB y hexadecimal) y los 3 colores dominantes con su porcentaje
- Luminancia media, mínima y máxima, contraste y saturación media
- Nitidez (cantidad de detalle/bordes)
- Cambio respecto al fotograma anterior y porcentaje de píxeles que cambiaron
  (esto mide el movimiento)
- Si es una escena nueva (corte) y a qué escena pertenece
- Si el fotograma es negro o blanco
- Hash perceptual (dHash de 64 bits): fotogramas parecidos tienen hashes
  parecidos, sirve para detectar duplicados

Y un **resumen** con las escenas detectadas y sus tiempos, fotogramas negros,
luminancia y color medio globales, movimiento medio y el fotograma con más
movimiento. También incluye los metadatos del vídeo: códec, resolución, FPS,
duración, bitrate y pistas de audio.

## Requisitos

- Python 3.10 o superior
- `numpy` (`pip install -r requirements.txt`)
- `ffmpeg` y `ffprobe` instalados y en el PATH

## Uso

```bash
# Análisis completo: genera video.analisis.json
python3 analizar_mp4.py video.mp4

# Elegir el archivo de salida
python3 analizar_mp4.py video.mp4 -o analisis.json

# Vídeos largos: analizar 1 de cada 30 fotogramas (1 por segundo a 30 FPS)
python3 analizar_mp4.py video.mp4 --cada 30

# Analizar a resolución completa (por defecto se reduce a 320 px de ancho,
# mucho más rápido y las métricas apenas cambian)
python3 analizar_mp4.py video.mp4 --ancho 0

# Ajustar la sensibilidad de detección de escenas (menor = más sensible)
python3 analizar_mp4.py video.mp4 --umbral-escena 10

# Solo los primeros 300 fotogramas, y JSON compacto
python3 analizar_mp4.py video.mp4 --max-fotogramas 300 --compacto
```

## Ejemplo de salida (recortado)

```json
{
  "metadatos": {
    "archivo": "promo-clip.mp4",
    "duracion_s": 8.0,
    "video": { "codec": "h264", "ancho": 1080, "alto": 1920, "fps": 30.0 }
  },
  "resumen": {
    "fotogramas_analizados": 240,
    "escenas_detectadas": 1,
    "fotogramas_negros": 0,
    "luminancia_media_global": 24.08,
    "color_medio_global": { "rgb": [14.4, 26.1, 32.3], "hex": "#0E1A20" },
    "movimiento_medio": 1.142
  },
  "fotogramas": [
    {
      "fotograma": 0,
      "tiempo_s": 0.0,
      "tiempo": "00:00:00.000",
      "escena": 1,
      "escena_nueva": true,
      "color_medio": { "rgb": [9.2, 18.1, 25.8], "hex": "#09121A" },
      "colores_dominantes": [
        { "hex": "#080818", "rgb": [8, 8, 24], "porcentaje": 66.31 }
      ],
      "luminancia_media": 16.78,
      "contraste": 4.29,
      "saturacion_media": 0.0653,
      "nitidez": 0.061,
      "cambio_anterior": null,
      "pixeles_cambiados_pct": null,
      "es_negro": false,
      "es_blanco": false,
      "hash_perceptual": "aa0f0f0f0f0c002a"
    }
  ]
}
```

En la carpeta `ejemplo/` hay un análisis real completo de `promo-clip.mp4`.

## Notas y limitaciones

- Los tiempos se calculan como `fotograma / fps`; en vídeos con FPS variable
  son aproximados.
- La detección de escenas compara cada fotograma con el anterior analizado;
  con `--cada N` los cortes se detectan entre fotogramas muestreados.
- El análisis visual es estadístico (color, luz, movimiento): no reconoce
  objetos, caras ni texto dentro del vídeo.

## Pruebas

```bash
python3 -m unittest discover -s tests -v
```

## Licencia

MIT. Puedes usarlo, modificarlo y compartirlo libremente.
