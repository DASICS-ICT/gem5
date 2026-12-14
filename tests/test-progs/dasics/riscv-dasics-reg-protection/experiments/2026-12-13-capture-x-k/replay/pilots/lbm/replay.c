// SPDX-License-Identifier: BSD-3-Clause
#include <fcntl.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <unistd.h>

#include "grid.h"

void invoke_lbm(double *source, double *destination);
void b_lbm(double *source, double *destination);

double grid_source[ELEMENTS] __attribute__((section(".lbm.source")));
double grid_destination[ELEMENTS] __attribute__((section(".lbm.destination")));

static void
transfer(const char *file, double *grid, int output)
{
    int flags = output ? (O_WRONLY | O_CREAT | O_EXCL) : O_RDONLY;
    int fd = open(file, flags, 0600);
    if (fd < 0) {
        perror(file);
        exit(3);
    }
    size_t remaining = GRID_BYTES;
    char *p = (char *)grid;
    while (remaining) {
        size_t chunk = remaining > 4194304 ? 4194304 : remaining;
        ssize_t n = output ? write(fd, p, chunk) : read(fd, p, chunk);
        if (n <= 0) {
            perror(file);
            exit(4);
        }
        p += n;
        remaining -= n;
    }
    if (close(fd)) {
        perror(file);
        exit(5);
    }
}

int
main(int argc, char **argv)
{
    transfer("source.bin", grid_source, 0);
    transfer("destination.bin", grid_destination, 0);
    if (argc == 1) {
        invoke_lbm(grid_source + MARGIN, grid_destination + MARGIN);
    } else if (argc == 2 && argv[1][0] == 'q') {
        // Validate the extracted body and snapshots in the same ELF on QEMU.
        b_lbm(grid_source + MARGIN, grid_destination + MARGIN);
    } else {
        return 6;
    }
    transfer("collided.bin", grid_destination, 1);
    return 0;
}
