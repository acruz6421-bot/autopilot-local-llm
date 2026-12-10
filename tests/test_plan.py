"""python -m unittest discover tests"""
import contextlib
import io
import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import autopilot as ap  # noqa: E402


def pc(gpu=None, vram=0, ram=32, disk=200, kind="nvme", os_name="windows", arch="amd64", vendor="nvidia", path="C:\\",
       ver="10"):
    gpus = [{"vendor": vendor, "name": gpu, "vram_gib": vram, "vram_free_gib": vram, "driver": ""}] if gpu else []
    return {"os": os_name, "os_version": ver, "arch": arch, "cpu": "x", "cores": 8, "ram_gib": ram,
            "ram_free_gib": ram, "gpus": gpus, "disks": [{"path": path, "kind": kind, "free_gb": disk}], "tools": {}}


class Plano(unittest.TestCase):
    def model(self, **k):
        return ap.plan(pc(**k))["model"] or "nenhum"

    def test_matriz(self):
        casos = [
            (dict(gpu="NVIDIA GeForce RTX 3060", vram=12, ram=64), "IQ3_XXS"),
            (dict(gpu="NVIDIA GeForce RTX 4070", vram=12, ram=24), "IQ3_XXS"),
            (dict(gpu="NVIDIA GeForce RTX 4060 Ti", vram=16, ram=32), "IQ3_XXS"),
            (dict(gpu="NVIDIA GeForce RTX 3070", vram=8, ram=32), "IQ2_S"),
            (dict(gpu="NVIDIA GeForce RTX 3070", vram=8, ram=16), "Gemma"),
            (dict(gpu="NVIDIA GeForce RTX 3090", vram=24, ram=32), "Balanced"),
            (dict(gpu="NVIDIA GeForce RTX 5090", vram=31.8, ram=64), "Ultra"),
            (dict(gpu="NVIDIA GeForce GTX 1650", vram=4, ram=16), "Gemma"),
            (dict(gpu="NVIDIA GeForce GTX 1080 Ti", vram=11, ram=32), "Gemma"),
            (dict(gpu="AMD Radeon RX 7800 XT", vram=16, ram=32, vendor="amd"), "IQ3_XXS"),
            (dict(gpu="AMD Radeon RX 580", vram=8, ram=32, vendor="amd"), "Gemma"),
            (dict(ram=16), "Gemma"),
            (dict(ram=4), "nenhum"),
            (dict(os_name="macos", arch="arm64", ram=64, ver="15.2"), "Ultra"),
            (dict(os_name="macos", arch="arm64", ram=16, ver="15.2"), "Gemma"),
            (dict(os_name="macos", arch="arm64", ram=64, ver="14.6"), "Gemma"),
            (dict(os_name="macos", arch="x86_64", ram=32, ver="15.2"), "Gemma"),
        ]
        for k, esperado in casos:
            with self.subTest(**k):
                self.assertIn(esperado, self.model(**k))

    def test_disco(self):
        base = dict(gpu="NVIDIA GeForce RTX 3060", vram=12, ram=64)
        self.assertIn("Gemma", self.model(**base, kind="hdd"))
        self.assertIn("Gemma", self.model(**base, disk=40))
        self.assertIn("Compact", self.model(gpu="NVIDIA GeForce RTX 4080", vram=16, ram=64, disk=40))
        self.assertIn("nenhum", self.model(**base, disk=3))

    def test_ajuste_fino_so_em_nvidia(self):
        amd = ap.plan(pc(gpu="AMD Radeon RX 7800 XT", vram=16, ram=32, vendor="amd"))
        self.assertNotIn("--set", amd["profiles"]["padrao"]["cmd"])

    def test_elastic_sempre_com_kv_resident(self):
        for prof in ap.plan(pc(gpu="NVIDIA GeForce RTX 3060", vram=12, ram=64))["profiles"].values():
            cmd = " ".join(prof["cmd"])
            self.assertEqual("vram-elastic" in cmd, "kv-resident" in cmd)

    def test_plan_check_nao_baixa_nem_salva(self):
        c = ap.plan(pc(gpu="NVIDIA GeForce RTX 3060", vram=12, ram=64))["plan_check"]
        self.assertIn("--plan", c)
        self.assertNotIn("--yes", c)
        self.assertNotIn("--save-preset", c)

    def test_pasta_de_dados_fora_do_c(self):
        c = ap.plan(pc(gpu="NVIDIA GeForce RTX 3060", vram=12, ram=64, path="D:\\"))["profiles"]["eco"]["cmd"]
        self.assertIn("D:\\strata-models", c)

    def test_nvidia_smi(self):
        g = ap.parse_nvidia_smi("NVIDIA GeForce RTX 3060, 12288, 3000, 610.62")
        self.assertEqual((g[0]["vram_gib"], g[0]["driver"]), (12.0, "610.62"))

    def test_cockpit(self):
        for k in (dict(gpu="NVIDIA GeForce RTX 3060", vram=12, ram=64), dict(ram=16)):
            c = ap.cockpit_config(ap.plan(pc(**k)))
            self.assertIn(c["default_profile"], c["profiles"])

    def test_llama_cpp_por_sistema(self):
        for os_name, instala, sobe in (("windows", "winget", "llama-server"), ("linux", "llama.app", "llama"),
                                       ("macos", "brew", "llama-server")):
            p = ap.plan(pc(ram=16, os_name=os_name))
            with self.subTest(os_name):
                self.assertIn(instala, p["install"][0])
                self.assertEqual(sobe, p["profiles"]["padrao"]["cmd"][0])

    def test_passos_sem_pular_numero(self):
        for k in (dict(gpu="NVIDIA GeForce RTX 3060", vram=12, ram=64), dict(ram=16, os_name="linux")):
            hw, saida = pc(**k), io.StringIO()
            with contextlib.redirect_stdout(saida):
                ap.print_text(hw, ap.plan(hw))
            nums = [int(n) for n in re.findall(r"^(\d)\) ", saida.getvalue(), re.M)]
            self.assertGreaterEqual(len(nums), 3)
            self.assertEqual(nums, list(range(1, len(nums) + 1)))


if __name__ == "__main__":
    unittest.main()
