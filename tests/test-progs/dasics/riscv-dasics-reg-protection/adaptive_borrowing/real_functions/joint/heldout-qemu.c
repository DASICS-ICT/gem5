/* SPDX-License-Identifier: BSD-3-Clause */
#include <errno.h>
#include <inttypes.h>
#include <qemu-plugin.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

QEMU_PLUGIN_EXPORT int qemu_plugin_version = QEMU_PLUGIN_VERSION;

/* Count dynamic calls in the ordinary guest, independently of gem5. */
static uint64_t addresses[3];
static const char *names[] = {"boundary", "setup", "chroma"};
static uint64_t visit;

static void
observed(unsigned int cpu, void *argument)
{
    const uint64_t slot = (uintptr_t)argument;
    if (cpu != 0) {
        abort();
    }
    if (slot == 0) {
        ++visit;
    }
    char row[64];
    snprintf(row, sizeof(row), "%" PRIu64 ",%s\n", visit, names[slot]);
    qemu_plugin_outs(row);
}

static void
translate(qemu_plugin_id_t id, struct qemu_plugin_tb *tb)
{
    const size_t len = qemu_plugin_tb_n_insns(tb);
    for (size_t i = 0; i < len; ++i) {
        struct qemu_plugin_insn *insn = qemu_plugin_tb_get_insn(tb, i);
        const uint64_t pc = qemu_plugin_insn_vaddr(insn);
        for (uintptr_t slot = 0; slot < 3; ++slot) {
            if (pc == addresses[slot]) {
                qemu_plugin_register_vcpu_insn_exec_cb(
                    insn, observed, QEMU_PLUGIN_CB_NO_REGS, (void *)slot);
            }
        }
    }
}

QEMU_PLUGIN_EXPORT int
qemu_plugin_install(qemu_plugin_id_t id, const qemu_info_t *info, int argc,
                    char **argv)
{
    if (argc != 3) {
        return -1;
    }
    for (unsigned i = 0; i < 3; ++i) {
        char *end;
        errno = 0;
        size_t length = strlen(names[i]);
        if (strncmp(argv[i], names[i], length) || argv[i][length] != '=') {
            return -1;
        }
        char *value = argv[i] + length + 1;
        addresses[i] = strtoull(value, &end, 0);
        if (errno || end == value || *end || !addresses[i]) {
            return -1;
        }
    }
    qemu_plugin_register_vcpu_tb_trans_cb(id, translate);
    return 0;
}
