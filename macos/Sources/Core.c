// The DVR host is not a general-purpose interpreter. Only signed resources
// from this bundle are on sys.path. No user site, startup code or -c/-m.
#define PY_SSIZE_T_CLEAN
#include <Python.h>
#include <mach/mach.h>
#include <mach-o/dyld.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <arpa/inet.h>
#include <sys/sysctl.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static PyObject *statistics(PyObject *module, PyObject *unused) {
    mach_port_t host = mach_host_self();
    host_cpu_load_info_data_t cpu;
    vm_statistics64_data_t vm;
    vm_size_t page;
    mach_msg_type_number_t count = HOST_CPU_LOAD_INFO_COUNT;
    kern_return_t c = host_statistics(host, HOST_CPU_LOAD_INFO, (host_info_t)&cpu, &count);
    count = HOST_VM_INFO64_COUNT;
    kern_return_t v = host_statistics64(host, HOST_VM_INFO64, (host_info64_t)&vm, &count);
    kern_return_t p = host_page_size(host, &page);
    mach_port_deallocate(mach_task_self(), host);
    uint64_t ram = 0;
    size_t size = sizeof(ram);
    if (c || v || p || sysctlbyname("hw.memsize", &ram, &size, NULL, 0)) {
        return PyErr_Format(PyExc_OSError, "System counters unavailable");
    }
    // Speculative pages are included in free_count. Don't add purgeable pages
    // again, nor count compressed memory or swap as a budget for a model.
    uint64_t available = ((uint64_t)vm.free_count + vm.inactive_count) * page;
    if (available > ram) available = ram;
    unsigned long long ticks = 0;
    for (size_t i=0; i<CPU_STATE_MAX; ++i) ticks += cpu.cpu_ticks[i];
    int pressure = 0;
    size = sizeof(pressure);
    sysctlbyname("kern.memorystatus_vm_pressure_level", &pressure, &size, NULL, 0);
    return Py_BuildValue("(KKKKi)", ticks, (unsigned long long)cpu.cpu_ticks[CPU_STATE_IDLE],
                         (unsigned long long)ram, (unsigned long long)available, pressure);
}

static PyObject *lan_addresses(PyObject *module, PyObject *unused) {
    struct ifaddrs *list;
    if (getifaddrs(&list)) return PyErr_SetFromErrno(PyExc_OSError);
    PyObject *result = PyList_New(0);
    for (struct ifaddrs *i=list; result && i; i=i->ifa_next) {
        unsigned int wanted = IFF_UP | IFF_MULTICAST;
        if ((i->ifa_flags & wanted) != wanted || i->ifa_flags & (IFF_LOOPBACK | IFF_POINTOPOINT) ||
            !i->ifa_addr || !i->ifa_netmask || i->ifa_addr->sa_family != AF_INET ||
            strncmp(i->ifa_name, "en", 2)) continue;
        char ip[INET_ADDRSTRLEN], mask[INET_ADDRSTRLEN];
        if (!inet_ntop(AF_INET, &((struct sockaddr_in *)i->ifa_addr)->sin_addr, ip, sizeof(ip)) ||
            !inet_ntop(AF_INET, &((struct sockaddr_in *)i->ifa_netmask)->sin_addr, mask, sizeof(mask))) continue;
        PyObject *address = PyUnicode_FromFormat("%s/%s", ip, mask);
        if (!address || PyList_Append(result, address)) Py_CLEAR(result);
        Py_XDECREF(address);
    }
    freeifaddrs(list);
    return result;
}

static PyMethodDef methods[] = {
    {"lan_addresses", lan_addresses, METH_NOARGS, "Active Ethernet and Wi-Fi links for local discovery."},
    {"statistics", statistics, METH_NOARGS, "CPU, idle, physical and available bytes, memory pressure."},
    {NULL, NULL, 0, NULL}
};
static struct PyModuleDef module = {PyModuleDef_HEAD_INIT, "veoveo_native", NULL, -1, methods};
static PyObject *init_native(void) { return PyModule_Create(&module); }

static void check(PyStatus s) {
    if (PyStatus_Exception(s)) Py_ExitStatusException(s);
}

int main(int argc, char **argv) {
    char raw[PATH_MAX], exe[PATH_MAX], root[PATH_MAX];
    uint32_t size = sizeof(raw);
    if (_NSGetExecutablePath(raw, &size) != 0 || !realpath(raw, exe)) return 70;
    strlcpy(root, exe, sizeof(root));
    for (int i=0; i<2; i++) {
        char *sep = strrchr(root, '/');
        if (!sep) return 70;
        *sep = '\0';
    }
    PyPreConfig pre;
    PyPreConfig_InitIsolatedConfig(&pre);
    pre.utf8_mode = 1;
    check(Py_PreInitialize(&pre));
    if (PyImport_AppendInittab("veoveo_native", init_native)) return 70;
    PyConfig cfg;
    PyConfig_InitIsolatedConfig(&cfg);
    cfg.site_import = 0;
    // A viewer closing its Unix socket must raise BrokenPipeError in the
    // writer, never terminate the four-camera process with SIGPIPE.
    cfg.install_signal_handlers = 1;
    cfg.write_bytecode = 0;
    cfg.parse_argv = 0;
    cfg.module_search_paths_set = 1;
    cfg.pathconfig_warnings = 0;
    cfg.buffered_stdio = 0;
    check(PyConfig_SetBytesArgv(&cfg, argc, argv));
    check(PyConfig_SetBytesString(&cfg, &cfg.executable, exe));
    check(PyConfig_SetBytesString(&cfg, &cfg.program_name, exe));
    check(PyConfig_SetBytesString(&cfg, &cfg.home, root));
    const char *folders[] = {"Resources/Python", "Frameworks", "Resources/Service"};
    for (int i=0; i<3; i++) {
        char path[PATH_MAX];
        if (snprintf(path,sizeof(path),"%s/%s",root,folders[i]) >= sizeof(path)) return 70;
        wchar_t *p = Py_DecodeLocale(path, NULL);
        if (!p) return 70;
        check(PyWideStringList_Append(&cfg.module_search_paths, p));
        PyMem_RawFree(p);
    }
    check(PyConfig_SetString(&cfg, &cfg.run_module, L"dvr"));
    check(Py_InitializeFromConfig(&cfg));
    PyConfig_Clear(&cfg);
    return Py_RunMain();
}
