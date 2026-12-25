import json
import struct
import unittest
import wave
from pathlib import Path
from tempfile import TemporaryDirectory

import numpy as np
from scipy.io import wavfile

from app.dsp import analyze, import_wav, render


class AudioEdits(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.src = Path(tmp.name) / "source.wav"
        self.dest = Path(tmp.name) / "target.wav"
        self.rate = 44100
        self.stereo = np.full((self.rate, 2), [16384, -8192], dtype=np.int16)
        wavfile.write(self.src, self.rate, self.stereo)

    def test_analyze_and_thumbnail(self):
        info = analyze(self.src)
        self.assertEqual(info["duration"], 1)
        self.assertEqual(info["sample_rate"], self.rate)
        self.assertEqual(info["channels"], 2)
        self.assertAlmostEqual(info["peak_db"], -6.021, places=3)
        self.assertEqual(info["peaks"], [0.5] * 240)
        samples = np.zeros((self.rate, 2), dtype=np.int16)
        samples[-1, 1] = -32768
        wavfile.write(self.src, self.rate, samples)
        self.assertEqual(analyze(self.src)["peaks"], [0] * 239 + [1])

    def test_peaks_in_window_and_bounds(self):
        from app.dsp import waveform

        x = np.zeros_like(self.stereo)
        x[22050, 1] = -32768
        wavfile.write(self.src, self.rate, x)
        result = waveform(self.src, 100, 0.25, 0.75)
        self.assertEqual(result["peaks"], [0] * 50 + [1] + [0] * 49)
        self.assertEqual(result["rate"], self.rate)
        for bad in (
            (1, 0, 1),
            (20480, 0, 1),
            (128, -1, 0.5),
            (128, 0.5, 0.2),
            (128, 0, 1.2),
            (128, float("nan"), 1),
        ):
            with self.assertRaises(ValueError):
                waveform(self.src, *bad)

    def test_selection_fades_and_format(self):
        original = self.src.read_bytes()
        info = render(
            self.src,
            self.dest,
            dict(start=0.1, end=0.7, rate=48000, channels=1, fade_in=10, fade_out=50, normalize=True),
        )
        self.assertEqual(self.src.read_bytes(), original)
        self.assertEqual(info["sample_rate"], 48000)
        self.assertAlmostEqual(info["duration"], 0.6)
        self.assertEqual(info["channels"], 1)
        self.assertAlmostEqual(info["peak_db"], -1, places=2)
        rate, data = wavfile.read(self.dest)
        self.assertEqual(rate, 48000)
        self.assertEqual(data.dtype, np.int16)
        self.assertEqual(data.shape, (28800,))
        self.assertEqual(data[0], 0)
        self.assertEqual(data[-1], 0)
        self.assertGreater(data[360], data[120])
        self.assertGreater(data[-1800], data[-600])
        self.assertEqual(analyze(self.dest)["peak_db"], info["peak_db"])

    def test_identity_and_attenuation(self):
        info = render(self.src, self.dest, {"rate": "original", "channels": 0})
        self.assertEqual(info["attenuation_db"], 0)
        np.testing.assert_array_equal(wavfile.read(self.dest)[1], self.stereo)
        info = render(self.src, self.dest, {"normalize": True, "gain_db": 8})
        self.assertAlmostEqual(info["attenuation_db"], 7, places=3)
        np.testing.assert_array_equal(wavfile.read(self.dest)[1][0], [32767, -16384])

    def test_silence_and_short_files(self):
        wavfile.write(self.src, 16000, np.zeros(10, np.int16))
        info = render(self.src, self.dest, {"channels": 2, "normalize": True, "fade_in": 20})
        self.assertEqual(info["channels"], 2)
        self.assertEqual(info["fade_in"], 0.625)
        self.assertEqual(info["peak_db"], -120)
        self.assertEqual(analyze(self.dest)["peaks"], [0] * 240)
        json.dumps(info, allow_nan=False)

    def test_import_pcm_and_float(self):
        for dtype in (np.uint8, np.int16, np.int32, np.float32, np.float64):
            data = np.array([-0.25, 0, 0.25])
            if dtype == np.uint8:
                data = (data + 1) * 128
            elif dtype in (np.int16, np.int32):
                data *= -np.iinfo(dtype).min
            wavfile.write(self.src, self.rate, data.astype(dtype))
            self.assertEqual(import_wav(self.src, self.dest), analyze(self.dest))
            np.testing.assert_array_equal(wavfile.read(self.dest)[1], [-8192, 0, 8192])
        with wave.open(str(self.src), "wb") as f:
            f.setparams((1, 3, 48000, 0, "NONE", "not compressed"))
            f.writeframes(b"".join(i.to_bytes(3, "little", signed=True) for i in (-(2**23), 0, 2**22)))
        import_wav(self.src, self.dest)
        np.testing.assert_array_equal(wavfile.read(self.dest)[1], [-32768, 0, 16384])

    def test_reject_bad_settings_and_source_overwrite(self):
        for values in (
            {"start": -0.1},
            {"start": 0.8, "end": 0.7},
            {"gain_db": 13},
            {"channels": 3},
            {"rate": 88888},
            {"fade_in": -1},
            {"fade_out": float("inf")},
            {"end": float("nan")},
            {"normalize": "false"},
            {"channels": True},
        ):
            with self.subTest(values=values), self.assertRaises(ValueError):
                render(self.src, self.dest, values)
        self.assertFalse(self.dest.exists())
        with self.assertRaises(ValueError):
            import_wav(self.src, self.src)

    def test_music_duration_boundary_is_inclusive_to_the_frame(self):
        wavfile.write(self.src, 8000, np.zeros(380 * 8000, np.int16))
        self.assertEqual(analyze(self.src)["duration"], 380)
        self.assertEqual(render(self.src, self.dest, {"start": 379, "end": 380})["duration"], 1)

    def test_reject_corrupt_and_overlong_input(self):
        for data in (
            np.zeros((3, 3), np.int16),
            np.zeros(380 * 8000 + 1, np.int16),
            np.array([np.nan]),
        ):
            wavfile.write(self.src, 8000, data)
            with self.assertRaises(ValueError):
                import_wav(self.src, self.dest)
        for raw in (
            b"bad",
            b"RIFF" + struct.pack("<I", 2**32 - 1) + b"WAVE",
            b"RIFF" + struct.pack("<I", 12) + b"WAVEdata" + struct.pack("<I", 2**32 - 1),
        ):
            self.src.write_bytes(raw)
            with self.assertRaises(ValueError):
                import_wav(self.src, self.dest)
        self.assertFalse(self.dest.exists())

    def test_extensible_and_odd_chunks(self):
        fmt = struct.pack("<HHIIHHHHI", 65534, 1, 48000, 96000, 2, 16, 22, 16, 4)
        fmt += bytes.fromhex("0100000000001000800000aa00389b71")
        chunks = b"WAVEJUNK" + struct.pack("<I", 3) + b"abc\0"
        chunks += b"fmt " + struct.pack("<I", 40) + fmt + b"data" + struct.pack("<Ihh", 4, -1234, 1000)
        self.src.write_bytes(b"RIFF" + struct.pack("<I", len(chunks)) + chunks)
        import_wav(self.src, self.dest)
        np.testing.assert_array_equal(wavfile.read(self.dest)[1], [-1234, 1000])

    def test_float_headroom_and_stereo_resampling(self):
        data = np.array([[-2.0, 0.5], [1.5, -1.0]], np.float32)
        wavfile.write(self.src, 48000, data)
        import_wav(self.src, self.dest)
        np.testing.assert_array_equal(wavfile.read(self.dest)[1], [[-32768, 8192], [24576, -16384]])
        render(self.src, self.dest, {"rate": 44100, "channels": 2})
        self.assertEqual(analyze(self.dest)["channels"], 2)
