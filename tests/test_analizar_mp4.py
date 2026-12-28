"""Pruebas del analizador: genera un vídeo sintético y comprueba el JSON."""

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from analizar_mp4 import analizar_video  # noqa: E402


def crear_video_prueba(destino: Path) -> None:
    """Vídeo de 2 s a 10 FPS: 1 s rojo y 1 s azul (un corte de escena)."""
    comando = [
        "ffmpeg", "-v", "quiet", "-y",
        "-f", "lavfi", "-i", "color=red:size=64x64:rate=10:duration=1",
        "-f", "lavfi", "-i", "color=blue:size=64x64:rate=10:duration=1",
        "-filter_complex", "[0:v][1:v]concat=n=2:v=1:a=0",
        "-c:v", "libx264", "-pix_fmt", "yuv420p",
        str(destino),
    ]
    subprocess.run(comando, check=True)


class TestAnalizador(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.carpeta = tempfile.TemporaryDirectory()
        cls.video = Path(cls.carpeta.name) / "prueba.mp4"
        crear_video_prueba(cls.video)
        cls.resultado = analizar_video(cls.video, progreso=False)

    @classmethod
    def tearDownClass(cls) -> None:
        cls.carpeta.cleanup()

    def test_metadatos(self) -> None:
        video = self.resultado["metadatos"]["video"]
        self.assertEqual(video["ancho"], 64)
        self.assertEqual(video["alto"], 64)
        self.assertAlmostEqual(video["fps"], 10.0, places=1)

    def test_todos_los_fotogramas(self) -> None:
        fotogramas = self.resultado["fotogramas"]
        self.assertEqual(len(fotogramas), 20)
        self.assertEqual(fotogramas[0]["fotograma"], 0)
        self.assertEqual(fotogramas[-1]["fotograma"], 19)
        self.assertAlmostEqual(fotogramas[-1]["tiempo_s"], 1.9, places=2)

    def test_colores(self) -> None:
        primero = self.resultado["fotogramas"][0]["color_medio"]["rgb"]
        ultimo = self.resultado["fotogramas"][-1]["color_medio"]["rgb"]
        self.assertGreater(primero[0], 200)   # rojo dominante al principio
        self.assertGreater(ultimo[2], 200)    # azul dominante al final

    def test_corte_de_escena(self) -> None:
        resumen = self.resultado["resumen"]
        self.assertEqual(resumen["escenas_detectadas"], 2)
        self.assertEqual(resumen["escenas"][1]["fotograma_inicio"], 10)
        self.assertEqual(resumen["fotograma_mas_movido"]["fotograma"], 10)

    def test_muestreo(self) -> None:
        resultado = analizar_video(self.video, cada=5, progreso=False)
        self.assertEqual(resultado["resumen"]["fotogramas_analizados"], 4)


if __name__ == "__main__":
    unittest.main()
