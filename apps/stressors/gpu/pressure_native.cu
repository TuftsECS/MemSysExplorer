// Fixed-SM memory-pressure experiments. Inspired by the independent SM/memory
// interference experiment in "Understanding GPU Resource Interference One Level
// Deeper" (SoCC 2025), https://github.com/eth-easl/vllm_profile/tree/main/inter_sm/mem_bw .
// This is a self-contained implementation, not the artifact's vLLM wrapper.
// CUDA >= 12.5 is required for cuGreenCtxStreamCreate. No clock/MIG changes.
#include <cuda.h>
#include <cuda_runtime.h>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstring>
#include <memory>
#include <stdexcept>
#include <string>
#include <thread>

#if CUDA_VERSION < 12050
#error "memory_pressure requires CUDA toolkit >= 12.5"
#endif

namespace {
thread_local std::string last_error;
void driver(CUresult result, const char* operation) {
    if (result == CUDA_SUCCESS) return;
    const char *name = nullptr, *description = nullptr;
    cuGetErrorName(result, &name);
    cuGetErrorString(result, &description);
    throw std::runtime_error(std::string(operation) + ": " +
        (name ? name : "CUDA error") + " " + (description ? description : ""));
}
void runtime(cudaError_t result, const char* operation) {
    if (result != cudaSuccess)
        throw std::runtime_error(std::string(operation) + ": " + cudaGetErrorString(result));
}
#define DRV(x) driver((x), #x)
#define RT(x) runtime((x), #x)
using Clock = std::chrono::steady_clock;

// Mapped pinned words are read/written with volatile accesses and system fences.
// Only the device updates started/completed/deadline; only the host updates stop.
// No device atomic is used as a host/device mutual-exclusion primitive.
struct alignas(64) Control {
    volatile unsigned stop, started, completed, padding;
    unsigned long long deadline_ns;
    volatile unsigned long long first_start_ns, last_end_ns;
    volatile unsigned long long heartbeat_ns;
    volatile unsigned heartbeat_started, heartbeat_completed;
};
__device__ __forceinline__ unsigned long long global_ns() {
    unsigned long long value;
    asm volatile("mov.u64 %0, %%globaltimer;" : "=l"(value));
    return value;
}
__global__ void seed_kernel(float* values, size_t count) {
    for (size_t i = size_t(blockIdx.x) * blockDim.x + threadIdx.x;
         i < count; i += size_t(gridDim.x) * blockDim.x)
        values[i] = 0.25f + float((i * 1664525ULL + 1013904223ULL) % 1021) / 1024.0f;
}
__global__ void stress_kernel(const volatile float* input, size_t count,
                             float* sinks, Control* control,
                             unsigned long long duration_ns) {
    __shared__ unsigned keep_running;
    const size_t tid = size_t(blockIdx.x) * blockDim.x + threadIdx.x;
    const size_t stride = size_t(gridDim.x) * blockDim.x;
    if (threadIdx.x == 0) {
        const auto now = global_ns();
        const auto prior = atomicCAS(&control->deadline_ns, 0ULL, now + duration_ns);
        if (prior == 0) control->first_start_ns = now;
        __threadfence_system();
        atomicAdd(const_cast<unsigned*>(&control->started), 1);
        __threadfence_system();
    }
    float accumulator = 0;
    size_t offset = tid % count;
    while (true) {
        if (threadIdx.x == 0)
            keep_running = !control->stop && global_ns() < control->deadline_ns;
        __syncthreads();
        if (!keep_running) break;
        // Coalesced reads, unique per-thread sink, bounded polling intervals.
        #pragma unroll 4
        for (int j = 0; j < 32; ++j) {
            accumulator += input[offset];
            offset += stride;
            if (offset >= count) offset %= count;
        }
        __syncthreads();
    }
    sinks[tid] = accumulator;
    __syncthreads();
    if (threadIdx.x == 0) {
        atomicMax(const_cast<unsigned long long*>(&control->last_end_ns), global_ns());
        __threadfence_system();
        atomicAdd(const_cast<unsigned*>(&control->completed), 1);
        __threadfence_system();
    }
}
// Additional controls preserve the original read/host-poll kernel above.
// Device-timed mode reads the shared mapped deadline only at initialization;
// its steady-state loop uses a thread-local deadline and no host stop polling.
template <bool Compute, bool HostPoll>
__global__ void control_stress_kernel(const volatile float* input, size_t count,
                                     float* sinks, Control* control,
                                     unsigned long long duration_ns) {
    __shared__ unsigned keep_running;
    const size_t tid = size_t(blockIdx.x) * blockDim.x + threadIdx.x;
    const size_t stride = size_t(gridDim.x) * blockDim.x;
    unsigned long long deadline = 0;
    if (threadIdx.x == 0) {
        const auto now = global_ns();
        const auto prior = atomicCAS(&control->deadline_ns, 0ULL, now + duration_ns);
        deadline = prior ? prior : now + duration_ns;
        if (prior == 0) control->first_start_ns = now;
        __threadfence_system();
        atomicAdd(const_cast<unsigned*>(&control->started), 1);
        __threadfence_system();
    }
    float accumulator = Compute ? float(tid % 31) / 32.0f : 0.0f;
    size_t offset = tid % count;
    while (true) {
        if (threadIdx.x == 0)
            keep_running = HostPoll
                ? (!control->stop && global_ns() < control->deadline_ns)
                : (global_ns() < deadline);
        __syncthreads();
        if (!keep_running) break;
        #pragma unroll 4
        for (int j = 0; j < 32; ++j) {
            if (Compute) {
                accumulator = fmaf(accumulator, 0.99999f, 0.00001f);
            } else {
                accumulator += input[offset];
                offset += stride;
                if (offset >= count) offset %= count;
            }
        }
        __syncthreads();
    }
    sinks[tid] = accumulator;
    __syncthreads();
    if (threadIdx.x == 0) {
        atomicMax(const_cast<unsigned long long*>(&control->last_end_ns), global_ns());
        __threadfence_system();
        atomicAdd(const_cast<unsigned*>(&control->completed), 1);
        __threadfence_system();
    }
}
__global__ void tiny_kernel(float* output) {
    if (threadIdx.x < 32) output[threadIdx.x] = float(threadIdx.x) + 1.0f;
}
__global__ void heartbeat_kernel(Control* control) {
    if (blockIdx.x == 0 && threadIdx.x == 0) {
        control->heartbeat_started = control->started;
        control->heartbeat_completed = control->completed;
        control->heartbeat_ns = global_ns();
        __threadfence_system();
    }
}
template <bool Copy>
__global__ void probe_kernel(const float* input, float* output, float* sinks, size_t count) {
    const size_t tid = size_t(blockIdx.x) * blockDim.x + threadIdx.x;
    float accumulator = 0;
    for (size_t i = tid; i < count; i += size_t(gridDim.x) * blockDim.x) {
        if (Copy) output[i] = input[i];
        else accumulator += input[i];
    }
    if (!Copy) sinks[tid] = accumulator;
}

struct Session {
    CUdevice device = 0;
    CUcontext previous = nullptr, primary = nullptr, target_context = nullptr, stress_context = nullptr;
    CUgreenCtx target = nullptr, stress = nullptr;
    CUstream target_stream = nullptr, stress_stream = nullptr;
    cudaEvent_t probe_start = nullptr, probe_end = nullptr;
    Control* host_control = nullptr;
    Control* device_control = nullptr;
    float *stress_input = nullptr, *stress_sinks = nullptr;
    float *probe_input = nullptr, *probe_output = nullptr, *probe_sinks = nullptr;
    float* tiny_output = nullptr;
    size_t stress_count = 0, probe_count = 0;
    unsigned total_sms = 0, target_sms = 0, stress_sms = 0, max_threads = 0;
    unsigned blocks = 0, threads = 0, duration_ms = 0;
    int stressor_mode = 0;
    int driver_version = 0;
    bool retained = false, launched = false;

    void current_target() { DRV(cuCtxSetCurrent(target_context)); }
    void current_stress() { DRV(cuCtxSetCurrent(stress_context)); }
    bool pending(CUstream stream) {
        auto result = cuStreamQuery(stream);
        if (result == CUDA_ERROR_NOT_READY) return true;
        DRV(result);
        return false;
    }
    void wait(CUstream stream, unsigned timeout_ms) {
        const auto deadline = Clock::now() + std::chrono::milliseconds(timeout_ms);
        while (pending(stream)) {
            if (Clock::now() >= deadline) throw std::runtime_error("CUDA stream completion timed out");
            std::this_thread::sleep_for(std::chrono::microseconds(100));
        }
    }
    bool active() {
        if (!launched) return false;
        current_stress();
        const bool waiting = pending(stress_stream);
        const bool running = host_control->started > host_control->completed;
        current_target();
        return waiting && running && !host_control->stop;
    }
    void stop() {
        if (!launched) return;
        host_control->stop = 1;
        __sync_synchronize();
        current_stress();
        // Device-timed mode intentionally ignores the host stop word.
        wait(stress_stream, stressor_mode == 2 ? duration_ms + 3000 : 3000);
        launched = false;
        current_target();
    }
    void cleanup() noexcept {
        // An unresponsive context is left for the worker's process deadline.
        // Do not free buffers that a still-running kernel may access.
        try { stop(); } catch (...) { return; }
        if (target_context) cuCtxSetCurrent(target_context);
        if (probe_start) cudaEventDestroy(probe_start);
        if (probe_end) cudaEventDestroy(probe_end);
        if (probe_input) cudaFree(probe_input);
        if (probe_output) cudaFree(probe_output);
        if (probe_sinks) cudaFree(probe_sinks);
        if (tiny_output) cudaFree(tiny_output);
        if (stress_context) cuCtxSetCurrent(stress_context);
        if (stress_input) cudaFree(stress_input);
        if (stress_sinks) cudaFree(stress_sinks);
        if (host_control) cuMemFreeHost(host_control);
        if (target_context) cuCtxSetCurrent(target_context);
        if (target_stream) cuStreamDestroy(target_stream);
        if (stress_context) cuCtxSetCurrent(stress_context);
        if (stress_stream) cuStreamDestroy(stress_stream);
        if (target) cuGreenCtxDestroy(target);
        if (stress) cuGreenCtxDestroy(stress);
        cuCtxSetCurrent(previous);
        if (retained) cuDevicePrimaryCtxRelease(device);
    }
    ~Session() { cleanup(); }
};
Session& get(void* pointer) {
    if (!pointer) throw std::runtime_error("closed Green Context session");
    return *static_cast<Session*>(pointer);
}
size_t footprint(size_t bytes) {
    if (bytes < 1024 * 1024 || bytes % sizeof(float))
        throw std::runtime_error("footprint must be at least 1 MiB and float-aligned");
    return bytes / sizeof(float);
}
void require_memory(size_t bytes) {
    size_t available = 0, total = 0;
    RT(cudaMemGetInfo(&available, &total));
    if (bytes > available / 2)
        throw std::runtime_error("native buffer allocation exceeds half of current free GPU memory");
}
int failure() noexcept {
    try { throw; }
    catch (const std::exception& error) { last_error = error.what(); }
    catch (...) { last_error = "unknown native exception"; }
    return -1;
}
void write_json(char* output, size_t capacity, const std::string& json) {
    if (!output || capacity <= json.size()) throw std::runtime_error("JSON output buffer too small");
    std::memcpy(output, json.c_str(), json.size() + 1);
}
}

extern "C" const char* gp_last_error() { return last_error.c_str(); }
extern "C" int gp_create(int device_id, unsigned requested_sms, size_t footprint_bytes, void** output) {
    try {
        if (!output) throw std::runtime_error("null session output");
        *output = nullptr;
        auto s = std::make_unique<Session>();
        DRV(cuInit(0));
        DRV(cuCtxGetCurrent(&s->previous));
        DRV(cuDeviceGet(&s->device, device_id));
        DRV(cuDriverGetVersion(&s->driver_version));
        DRV(cuDevicePrimaryCtxRetain(&s->primary, s->device));
        s->retained = true;
        DRV(cuCtxSetCurrent(s->primary));
        int maximum = 0;
        DRV(cuDeviceGetAttribute(&maximum, CU_DEVICE_ATTRIBUTE_MAX_THREADS_PER_BLOCK, s->device));
        s->max_threads = unsigned(maximum);
        CUdevResource all{}, group{}, remaining{}, actual{};
        DRV(cuDeviceGetDevResource(s->device, &all, CU_DEV_RESOURCE_TYPE_SM));
        s->total_sms = all.sm.smCount;
        if (!requested_sms || requested_sms >= s->total_sms)
            throw std::runtime_error("target SM request must leave a nonempty stressor partition");
        unsigned groups = 1;
        DRV(cuDevSmResourceSplitByCount(&group, &groups, &all, &remaining, 0, requested_sms));
        if (groups != 1 || remaining.type != CU_DEV_RESOURCE_TYPE_SM || remaining.sm.smCount == 0)
            throw std::runtime_error("device cannot create two nonempty disjoint SM partitions");
        CUdevResourceDesc target_desc{}, stress_desc{};
        DRV(cuDevResourceGenerateDesc(&target_desc, &group, 1));
        DRV(cuDevResourceGenerateDesc(&stress_desc, &remaining, 1));
        DRV(cuGreenCtxCreate(&s->target, target_desc, s->device, CU_GREEN_CTX_DEFAULT_STREAM));
        DRV(cuGreenCtxCreate(&s->stress, stress_desc, s->device, CU_GREEN_CTX_DEFAULT_STREAM));
        DRV(cuCtxFromGreenCtx(&s->target_context, s->target));
        DRV(cuCtxFromGreenCtx(&s->stress_context, s->stress));
        DRV(cuGreenCtxGetDevResource(s->target, &actual, CU_DEV_RESOURCE_TYPE_SM));
        s->target_sms = actual.sm.smCount;
        DRV(cuGreenCtxGetDevResource(s->stress, &actual, CU_DEV_RESOURCE_TYPE_SM));
        s->stress_sms = actual.sm.smCount;
        DRV(cuGreenCtxStreamCreate(&s->target_stream, s->target, CU_STREAM_NON_BLOCKING, 0));
        DRV(cuGreenCtxStreamCreate(&s->stress_stream, s->stress, CU_STREAM_NON_BLOCKING, 0));
        s->current_stress();
        DRV(cuMemHostAlloc(reinterpret_cast<void**>(&s->host_control), sizeof(Control),
                           CU_MEMHOSTALLOC_PORTABLE | CU_MEMHOSTALLOC_DEVICEMAP));
        std::memset(s->host_control, 0, sizeof(Control));
        CUdeviceptr mapped = 0;
        DRV(cuMemHostGetDevicePointer(&mapped, s->host_control, 0));
        s->device_control = reinterpret_cast<Control*>(mapped);
        s->stress_count = footprint(footprint_bytes);
        require_memory(footprint_bytes + size_t(s->stress_sms) * 32 * s->max_threads * sizeof(float));
        RT(cudaMalloc(&s->stress_input, footprint_bytes));
        // Bounded grid: up to 32 blocks per stressor SM.
        RT(cudaMalloc(&s->stress_sinks, size_t(s->stress_sms) * 32 * s->max_threads * sizeof(float)));
        seed_kernel<<<s->stress_sms * 8, 256, 0, reinterpret_cast<cudaStream_t>(s->stress_stream)>>>(
            s->stress_input, s->stress_count);
        RT(cudaGetLastError());
        s->wait(s->stress_stream, 10000);
        s->current_target();
        RT(cudaEventCreate(&s->probe_start));
        RT(cudaEventCreate(&s->probe_end));
        RT(cudaMalloc(&s->tiny_output, 32 * sizeof(float)));
        // Prime the target kernel before any persistent pressure kernel exists.
        // CUDA lazy module/kernel initialization may otherwise serialize the
        // first target launch behind the stressor, defeating the overlap probe.
        heartbeat_kernel<<<1, 1, 0, reinterpret_cast<cudaStream_t>(s->target_stream)>>>(s->device_control);
        tiny_kernel<<<1, 32, 0, reinterpret_cast<cudaStream_t>(s->target_stream)>>>(s->tiny_output);
        RT(cudaGetLastError());
        s->wait(s->target_stream, 10000);
        *output = s.release();
        return 0;
    } catch (...) { return failure(); }
}
extern "C" int gp_info(void* pointer, char* output, size_t capacity) {
    try {
        auto& s = get(pointer);
        write_json(output, capacity, "{\"native_abi_version\":1,\"total_sms\":" + std::to_string(s.total_sms) +
            ",\"target_sms\":" + std::to_string(s.target_sms) +
            ",\"stressor_sms\":" + std::to_string(s.stress_sms) +
            ",\"driver_version\":" + std::to_string(s.driver_version) +
            ",\"stressor_footprint_bytes\":" + std::to_string(s.stress_count * sizeof(float)) +
            ",\"target_stream\":" + std::to_string(reinterpret_cast<uintptr_t>(s.target_stream)) +
            ",\"split_flags\":0,\"stressor_partition\":\"split_remainder\"" +
            ",\"control_abi_version\":1,\"stressor_modes\":[\"read_host\",\"compute_host\",\"read_device\"]}");
        return 0;
    } catch (...) { return failure(); }
}
extern "C" int gp_make_target_current(void* pointer) {
    try { get(pointer).current_target(); return 0; } catch (...) { return failure(); }
}
extern "C" int gp_start_mode(void* pointer, unsigned blocks, unsigned threads,
                             unsigned duration_ms, int mode) {
    try {
        auto& s = get(pointer);
        if (s.launched) throw std::runtime_error("stop previous pressure launch first");
        if (mode < 0 || mode > 2 || !blocks || blocks > s.stress_sms * 32 || threads < 32 ||
            threads > s.max_threads || threads % 32 || duration_ms < 50 || duration_ms > 10000)
            throw std::runtime_error("invalid pressure launch (blocks<=32*stressorSMs, warp-aligned threads, duration 50..10000 ms)");
        s.blocks = blocks; s.threads = threads; s.duration_ms = duration_ms; s.stressor_mode = mode;
        std::memset(s.host_control, 0, sizeof(Control));
        __sync_synchronize();
        s.current_stress();
        auto stream = reinterpret_cast<cudaStream_t>(s.stress_stream);
        const auto duration_ns = static_cast<unsigned long long>(duration_ms) * 1000000ULL;
        if (mode == 0)
            stress_kernel<<<blocks, threads, 0, stream>>>(
                s.stress_input, s.stress_count, s.stress_sinks, s.device_control, duration_ns);
        else if (mode == 1)
            control_stress_kernel<true, true><<<blocks, threads, 0, stream>>>(
                s.stress_input, s.stress_count, s.stress_sinks, s.device_control, duration_ns);
        else
            control_stress_kernel<false, false><<<blocks, threads, 0, stream>>>(
                s.stress_input, s.stress_count, s.stress_sinks, s.device_control, duration_ns);
        RT(cudaGetLastError());
        s.launched = true;
        const auto deadline = Clock::now() + std::chrono::milliseconds(2000);
        while (!s.host_control->started && s.pending(s.stress_stream)) {
            if (Clock::now() >= deadline) throw std::runtime_error("pressure readiness timed out");
            std::this_thread::sleep_for(std::chrono::microseconds(100));
        }
        if (!s.active()) throw std::runtime_error("pressure ended before readiness");
        s.current_target();
        heartbeat_kernel<<<1, 1, 0, reinterpret_cast<cudaStream_t>(s.target_stream)>>>(s.device_control);
        RT(cudaGetLastError());
        s.wait(s.target_stream, 2000);
        if (!s.active() || s.host_control->heartbeat_started == 0 ||
            s.host_control->heartbeat_completed != 0)
            throw std::runtime_error("target heartbeat did not overlap active stressor");
        return 0;
    } catch (...) { return failure(); }
}
extern "C" int gp_start(void* pointer, unsigned blocks, unsigned threads, unsigned duration_ms) {
    return gp_start_mode(pointer, blocks, threads, duration_ms, 0);
}
extern "C" int gp_status(void* pointer, char* output, size_t capacity) {
    try {
        auto& s = get(pointer);
        const bool active = s.active();
        const auto* c = s.host_control;
        write_json(output, capacity, "{\"pressure_active\":" + std::string(active ? "true" : "false") +
            ",\"started_blocks\":" + std::to_string(c->started) +
            ",\"completed_blocks\":" + std::to_string(c->completed) +
            ",\"blocks\":" + std::to_string(s.blocks) + ",\"threads\":" + std::to_string(s.threads) +
            ",\"duration_ms\":" + std::to_string(s.duration_ms) +
            ",\"stressor_mode\":\"" + std::string(
                s.stressor_mode == 0 ? "read_host" : s.stressor_mode == 1 ? "compute_host" : "read_device") + "\"" +
            ",\"early_stop_supported\":" + std::string(s.stressor_mode == 2 ? "false" : "true") +
            ",\"first_start_device_ns\":" + std::to_string(c->first_start_ns) +
            ",\"last_end_device_ns\":" + std::to_string(c->last_end_ns) +
            ",\"heartbeat_device_ns\":" + std::to_string(c->heartbeat_ns) +
            ",\"heartbeat_started_blocks\":" + std::to_string(c->heartbeat_started) +
            ",\"heartbeat_completed_blocks\":" + std::to_string(c->heartbeat_completed));
        // Append the terminator separately to keep every status field explicit.
        const size_t n = std::strlen(output);
        if (n + 2 > capacity) throw std::runtime_error("JSON output buffer too small");
        output[n] = '}'; output[n + 1] = '\0';
        return 0;
    } catch (...) { return failure(); }
}
extern "C" int gp_stop(void* pointer) {
    try { get(pointer).stop(); return 0; } catch (...) { return failure(); }
}
extern "C" int gp_launch_tiny(void* pointer) {
    try {
        auto& s = get(pointer);
        s.current_target();
        tiny_kernel<<<1, 32, 0, reinterpret_cast<cudaStream_t>(s.target_stream)>>>(s.tiny_output);
        RT(cudaGetLastError());
        return 0;
    } catch (...) { return failure(); }
}
extern "C" int gp_check_tiny(void* pointer) {
    try {
        auto& s = get(pointer);
        if (s.launched) throw std::runtime_error("stop pressure before checking tiny control");
        s.current_target();
        s.wait(s.target_stream, 10000);
        float observed[32];
        RT(cudaMemcpy(observed, s.tiny_output, sizeof(observed), cudaMemcpyDeviceToHost));
        for (unsigned i = 0; i < 32; ++i)
            if (observed[i] != float(i) + 1.0f)
                throw std::runtime_error("tiny control numerical check failed");
        return 0;
    } catch (...) { return failure(); }
}
extern "C" int gp_measure_control(void* pointer, int kind, unsigned repeats, float* elapsed_ms) {
    try {
        auto& s = get(pointer);
        if (!elapsed_ms || (kind != 0 && kind != 1) || !repeats || repeats > 1000 ||
            (kind == 0 && repeats != 1))
            throw std::runtime_error("invalid native timing control parameters");
        s.current_target();
        auto stream = reinterpret_cast<cudaStream_t>(s.target_stream);
        RT(cudaEventRecord(s.probe_start, stream));
        if (kind == 1)
            for (unsigned i = 0; i < repeats; ++i)
                tiny_kernel<<<1, 32, 0, stream>>>(s.tiny_output);
        RT(cudaGetLastError());
        RT(cudaEventRecord(s.probe_end, stream));
        s.wait(s.target_stream, 10000);
        RT(cudaEventElapsedTime(elapsed_ms, s.probe_start, s.probe_end));
        // Adjacent empty events can quantize to zero; retain that valid control.
        if (!std::isfinite(*elapsed_ms) || *elapsed_ms < 0)
            throw std::runtime_error("negative/nonfinite timing control duration");
        return 0;
    } catch (...) { return failure(); }
}
extern "C" int gp_prepare_probe(void* pointer, size_t bytes) {
    try {
        auto& s = get(pointer);
        if (s.launched) throw std::runtime_error("stop pressure before preparing probe buffers");
        const size_t count = footprint(bytes);
        if (count == s.probe_count) return 0;
        s.current_target();
        s.wait(s.target_stream, 10000);
        if (s.probe_input) { RT(cudaFree(s.probe_input)); s.probe_input = nullptr; }
        if (s.probe_output) { RT(cudaFree(s.probe_output)); s.probe_output = nullptr; }
        if (s.probe_sinks) { RT(cudaFree(s.probe_sinks)); s.probe_sinks = nullptr; }
        s.probe_count = 0;
        require_memory(bytes * 2 + size_t(s.target_sms) * 8 * 256 * sizeof(float));
        RT(cudaMalloc(&s.probe_input, bytes));
        RT(cudaMalloc(&s.probe_output, bytes));
        RT(cudaMalloc(&s.probe_sinks, size_t(s.target_sms) * 8 * 256 * sizeof(float)));
        auto stream = reinterpret_cast<cudaStream_t>(s.target_stream);
        seed_kernel<<<s.target_sms * 8, 256, 0, stream>>>(s.probe_input, count);
        probe_kernel<true><<<s.target_sms * 8, 256, 0, stream>>>(s.probe_input, s.probe_output, s.probe_sinks, count);
        probe_kernel<false><<<s.target_sms * 8, 256, 0, stream>>>(s.probe_input, s.probe_output, s.probe_sinks, count);
        RT(cudaGetLastError());
        s.wait(s.target_stream, 10000);
        s.probe_count = count;
        return 0;
    } catch (...) { return failure(); }
}
extern "C" int gp_measure_probe(void* pointer, int copy, size_t bytes, unsigned repeats,
                                 float* elapsed_ms, unsigned long long* logical_bytes) {
    try {
        auto& s = get(pointer);
        if (!elapsed_ms || !logical_bytes || (copy != 0 && copy != 1) || !repeats || repeats > 1000)
            throw std::runtime_error("invalid probe parameters");
        if (!s.probe_count || bytes != s.probe_count * sizeof(float))
            throw std::runtime_error("call prepare_probe for this footprint before measurement");
        s.current_target();
        auto stream = reinterpret_cast<cudaStream_t>(s.target_stream);
        RT(cudaEventRecord(s.probe_start, stream));
        for (unsigned i = 0; i < repeats; ++i) {
            if (copy) probe_kernel<true><<<s.target_sms * 8, 256, 0, stream>>>(
                s.probe_input, s.probe_output, s.probe_sinks, s.probe_count);
            else probe_kernel<false><<<s.target_sms * 8, 256, 0, stream>>>(
                s.probe_input, s.probe_output, s.probe_sinks, s.probe_count);
        }
        RT(cudaGetLastError());
        RT(cudaEventRecord(s.probe_end, stream));
        s.wait(s.target_stream, 10000);
        RT(cudaEventElapsedTime(elapsed_ms, s.probe_start, s.probe_end));
        *logical_bytes = static_cast<unsigned long long>(bytes) * repeats * (copy ? 2 : 1);
        if (!std::isfinite(*elapsed_ms) || *elapsed_ms <= 0)
            throw std::runtime_error("nonpositive/nonfinite probe duration");
        return 0;
    } catch (...) { return failure(); }
}
extern "C" int gp_destroy(void* pointer) {
    try {
        if (!pointer) return 0;
        auto* session = static_cast<Session*>(pointer);
        session->stop();
        delete session;
        return 0;
    } catch (...) { return failure(); }
}
