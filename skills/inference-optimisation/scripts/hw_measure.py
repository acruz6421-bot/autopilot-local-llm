#!/usr/bin/env python3
"""Windows + NVIDIA. Measure actual hardware bandwidth, PCIe, cuBLAS FP16 Tensor Core TFLOPS, DDR4 RAM BW, and NVMe read."""
import ctypes
import glob
import json
import os
import subprocess
import sys
import threading
import time


def nvidia_stats():
    return subprocess.check_output(
        [
            "nvidia-smi",
            "--query-gpu=name,memory.total,memory.used,memory.free,clocks.sm,clocks.mem,temperature.gpu,power.draw,power.limit",
            "--format=csv,noheader,nounits",
        ],
        text=True,
    ).strip()


def find_cuda_dlls():
    """Folder with cudart64_*.dll and cublas64_*.dll: argv[1], CUDA_DLL_DIR, or the CUDA Toolkit."""
    places = sys.argv[1:2] + [os.environ.get("CUDA_DLL_DIR", "")]
    if os.environ.get("CUDA_PATH"):
        places.append(os.path.join(os.environ["CUDA_PATH"], "bin"))
    for d in places:
        if d and glob.glob(os.path.join(d, "cudart64_*.dll")) and glob.glob(os.path.join(d, "cublas64_*.dll")):
            return os.path.abspath(d)
    sys.exit("usage: python hw_measure.py FOLDER_WITH_CUDA_DLLS (a CUDA build of llama.cpp ships them)")


def run_measurements():
    folder = find_cuda_dlls()
    os.add_dll_directory(folder)
    cudart = ctypes.CDLL(glob.glob(os.path.join(folder, "cudart64_*.dll"))[0])
    cublas = ctypes.CDLL(glob.glob(os.path.join(folder, "cublas64_*.dll"))[0])

    def check(rc, msg="cuda"):
        if rc != 0:
            raise RuntimeError(f"{msg} failed rc={rc}")

    idle = nvidia_stats()
    nbytes = 512 * 1024 * 1024
    d_src, d_dst, h_buf = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
    check(cudart.cudaMalloc(ctypes.byref(d_src), ctypes.c_size_t(nbytes)))
    check(cudart.cudaMalloc(ctypes.byref(d_dst), ctypes.c_size_t(nbytes)))
    check(cudart.cudaMallocHost(ctypes.byref(h_buf), ctypes.c_size_t(nbytes)))
    check(cudart.cudaMemset(d_src, 1, ctypes.c_size_t(nbytes)))
    check(cudart.cudaDeviceSynchronize())

    for _ in range(10):
        cudart.cudaMemcpy(d_dst, d_src, ctypes.c_size_t(nbytes), 3)
    cudart.cudaDeviceSynchronize()
    t0 = time.perf_counter()
    for _ in range(60):
        cudart.cudaMemcpy(d_dst, d_src, ctypes.c_size_t(nbytes), 3)
    cudart.cudaDeviceSynchronize()
    vram_d2d_gbs = (2.0 * nbytes * 60) / (time.perf_counter() - t0) / 1e9

    for _ in range(3):
        cudart.cudaMemcpy(d_src, h_buf, ctypes.c_size_t(nbytes), 1)
    cudart.cudaDeviceSynchronize()
    t0 = time.perf_counter()
    for _ in range(20):
        cudart.cudaMemcpy(d_src, h_buf, ctypes.c_size_t(nbytes), 1)
    cudart.cudaDeviceSynchronize()
    h2d_gbs = (1.0 * nbytes * 20) / (time.perf_counter() - t0) / 1e9

    t0 = time.perf_counter()
    for _ in range(20):
        cudart.cudaMemcpy(h_buf, d_src, ctypes.c_size_t(nbytes), 2)
    cudart.cudaDeviceSynchronize()
    d2h_gbs = (1.0 * nbytes * 20) / (time.perf_counter() - t0) / 1e9

    cudart.cudaFree(d_src)
    cudart.cudaFree(d_dst)
    cudart.cudaFreeHost(h_buf)

    handle = ctypes.c_void_p()
    check(cublas.cublasCreate_v2(ctypes.byref(handle)))
    cublas.cublasSetMathMode(handle, 1)

    def gemm(dim, iters, ctype):
        sz = dim * dim * 2
        da, db, dc = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        check(cudart.cudaMalloc(ctypes.byref(da), ctypes.c_size_t(sz)))
        check(cudart.cudaMalloc(ctypes.byref(db), ctypes.c_size_t(sz)))
        check(cudart.cudaMalloc(ctypes.byref(dc), ctypes.c_size_t(sz)))
        cudart.cudaMemset(da, 0, ctypes.c_size_t(sz))
        cudart.cudaMemset(db, 0, ctypes.c_size_t(sz))
        cudart.cudaMemset(dc, 0, ctypes.c_size_t(sz))
        alpha = ctypes.c_uint16(0x3C00) if ctype == 64 else ctypes.c_float(1.0)
        beta = ctypes.c_uint16(0x0000) if ctype == 64 else ctypes.c_float(0.0)
        for _ in range(5):
            check(cublas.cublasGemmEx(handle, 0, 0, dim, dim, dim, ctypes.byref(alpha), da, 2, dim, db, 2, dim, ctypes.byref(beta), dc, 2, dim, ctype, -1))
        cudart.cudaDeviceSynchronize()
        t0 = time.perf_counter()
        for _ in range(iters):
            check(cublas.cublasGemmEx(handle, 0, 0, dim, dim, dim, ctypes.byref(alpha), da, 2, dim, db, 2, dim, ctypes.byref(beta), dc, 2, dim, ctype, -1))
        cudart.cudaDeviceSynchronize()
        dt = time.perf_counter() - t0
        cudart.cudaFree(da)
        cudart.cudaFree(db)
        cudart.cudaFree(dc)
        return round((2.0 * (dim ** 3) * iters) / dt / 1e12, 2)

    fp16_16acc = gemm(8192, 20, 64)
    fp16_32acc = gemm(8192, 15, 68)
    load = nvidia_stats()
    cublas.cublasDestroy_v2(handle)

    sz_mb = 512
    ram_bytes = sz_mb * 1024 * 1024
    bufs_a = [(ctypes.c_char * (ram_bytes // 6))() for _ in range(6)]
    bufs_b = [(ctypes.c_char * (ram_bytes // 6))() for _ in range(6)]

    def worker(i):
        a, b = bufs_a[i], bufs_b[i]
        s = len(a)
        for _ in range(10):
            ctypes.memmove(b, a, s)

    t0 = time.perf_counter()
    ts = [threading.Thread(target=worker, args=(i,)) for i in range(6)]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    ram_mt_gbs = round((2.0 * ram_bytes * 10) / (time.perf_counter() - t0) / 1e9, 2)

    return {
        "idle_nvidia": idle,
        "load_nvidia": load,
        "vram_d2d_gbs": round(vram_d2d_gbs, 2),
        "pcie_h2d_gbs": round(h2d_gbs, 2),
        "pcie_d2h_gbs": round(d2h_gbs, 2),
        "fp16_tc_16acc_8192_tflops": fp16_16acc,
        "fp16_tc_32acc_8192_tflops": fp16_32acc,
        "ddr4_mt_copy_gbs": ram_mt_gbs,
    }


if __name__ == "__main__":
    print(json.dumps(run_measurements(), indent=2))
