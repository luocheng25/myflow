// Hardware counters of one GPU read in-process around a window of work (rocprofiler-sdk device counting service): kernels
// are neither serialized nor traced, so the counts are those of the real steady state. C API for ctypes. A process with
// this library holds two more hardware queues on every GPU, so only one process of a version gets it: a GPU with more
// queues than it can run at once (24) shares its time out between them, and everything is 30-150 times slower.
#include <rocprofiler-sdk/registration.h>
#include <rocprofiler-sdk/rocprofiler.h>

#include <cstdio>
#include <cstring>
#include <map>
#include <sstream>
#include <string>
#include <vector>

struct Sampler
{
    rocprofiler_agent_v0_t                agent{};
    rocprofiler_context_id_t              ctx{};
    rocprofiler_buffer_id_t               buf{};
    rocprofiler_counter_config_id_t       config{.handle = 0};
    std::map<std::string, rocprofiler_counter_id_t> known;
    std::vector<rocprofiler_counter_id_t> want;
    size_t                                records = 0;
};
static std::vector<Sampler*> g;

static int check(rocprofiler_status_t s, const char* what)
{
    if(s != ROCPROFILER_STATUS_SUCCESS) fprintf(stderr, "[hwc] %s: %s\n", what, rocprofiler_get_status_string(s));
    return s == ROCPROFILER_STATUS_SUCCESS ? 0 : -int(s) - 1;
}

static int tool_init(rocprofiler_client_finalize_t, void*)
{
    rocprofiler_query_available_agents(
        ROCPROFILER_AGENT_INFO_VERSION_0,
        [](rocprofiler_agent_version_t, const void** arr, size_t n, void*) {
            for(size_t i = 0; i < n; ++i)
            {
                auto* a = static_cast<const rocprofiler_agent_v0_t*>(arr[i]);
                if(a->type == ROCPROFILER_AGENT_TYPE_GPU)
                {
                    auto* s  = new Sampler;
                    s->agent = *a;
                    g.push_back(s);
                }
            }
            return ROCPROFILER_STATUS_SUCCESS;
        },
        sizeof(rocprofiler_agent_t), nullptr);
    for(auto* s : g)
    {
        check(rocprofiler_create_context(&s->ctx), "context");
        check(rocprofiler_create_buffer(s->ctx, 4096, 2048, ROCPROFILER_BUFFER_POLICY_LOSSLESS,
                  [](rocprofiler_context_id_t, rocprofiler_buffer_id_t, rocprofiler_record_header_t**, size_t, void*,
                     uint64_t) {}, nullptr, &s->buf), "buffer");
        rocprofiler_callback_thread_t t{};
        check(rocprofiler_create_callback_thread(&t), "thread");
        check(rocprofiler_assign_callback_thread(s->buf, t), "assign thread");
        check(rocprofiler_configure_device_counting_service(s->ctx, s->buf, s->agent.id,
                  [](rocprofiler_context_id_t c, rocprofiler_agent_id_t, rocprofiler_device_counting_agent_cb_t set,
                     void* u) { if(static_cast<Sampler*>(u)->config.handle) set(c, static_cast<Sampler*>(u)->config); },
                  s), "device counting");
    }
    return 0;
}

extern "C" {
rocprofiler_tool_configure_result_t* rocprofiler_configure(uint32_t, const char*, uint32_t, rocprofiler_client_id_t* id)
{
    id->name        = "hwc";
    static auto cfg = rocprofiler_tool_configure_result_t{sizeof(rocprofiler_tool_configure_result_t), &tool_init,
                                                          nullptr, nullptr};
    return &cfg;
}

int hwc_agents() { return int(g.size()); }
int hwc_bdf(int i) { return int(g[i]->agent.location_id) | int(g[i]->agent.domain) << 16; }

int hwc_start(int i, const char* csv)
{
    auto* s = g[i];
    if(s->known.empty())
        rocprofiler_iterate_agent_supported_counters(
            s->agent.id,
            [](rocprofiler_agent_id_t, rocprofiler_counter_id_t* c, size_t n, void* u) {
                for(size_t k = 0; k < n; ++k)
                {
                    rocprofiler_counter_info_v0_t info;
                    rocprofiler_query_counter_info(c[k], ROCPROFILER_COUNTER_INFO_VERSION_0, &info);
                    (*static_cast<std::map<std::string, rocprofiler_counter_id_t>*>(u))[info.name] = c[k];
                }
                return ROCPROFILER_STATUS_SUCCESS;
            },
            &s->known);
    s->want.clear();
    s->records = 0;
    std::stringstream in(csv);
    for(std::string name; std::getline(in, name, ',');)
    {
        if(!s->known.count(name)) return fprintf(stderr, "[hwc] no counter %s\n", name.c_str()), -1000;
        s->want.push_back(s->known[name]);
        rocprofiler_counter_info_v1_t info;
        rocprofiler_query_counter_info(s->want.back(), ROCPROFILER_COUNTER_INFO_VERSION_1, &info);
        s->records += info.dimensions_instances_count;
    }
    s->config = {.handle = 0};  // a config passed in would be extended, not replaced
    if(int e = check(rocprofiler_create_counter_config(s->agent.id, s->want.data(), s->want.size(), &s->config), "config"))
        return e;
    if(int e = check(rocprofiler_start_context(s->ctx), "start")) return e;
    return int(s->want.size());
}

int hwc_read(int i, double* out)  // each counter summed over its instances
{
    auto*  s = g[i];
    std::vector<rocprofiler_counter_record_t> rec(s->records + 65536);
    size_t n = rec.size();
    if(int e = check(rocprofiler_sample_device_counting_service(s->ctx, {}, ROCPROFILER_COUNTER_FLAG_NONE, rec.data(), &n),
                     "sample"))
        return e;
    for(size_t k = 0; k < s->want.size(); ++k) out[k] = 0;
    for(size_t r = 0; r < n; ++r)
    {
        rocprofiler_counter_id_t id{};
        rocprofiler_query_record_counter_id(rec[r].id, &id);
        for(size_t k = 0; k < s->want.size(); ++k)
            if(s->want[k].handle == id.handle) out[k] += rec[r].counter_value;
    }
    return int(n);
}

int hwc_stop(int i)
{
    int e = check(rocprofiler_stop_context(g[i]->ctx), "stop");
    check(rocprofiler_destroy_counter_config(g[i]->config), "destroy config");
    return e;
}
}
