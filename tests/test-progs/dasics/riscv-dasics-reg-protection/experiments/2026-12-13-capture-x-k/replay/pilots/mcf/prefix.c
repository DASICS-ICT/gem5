// SPDX-License-Identifier: BSD-3-Clause
#include <stdint.h>

#include "defines.h"

#define RUN_CALLS 256

extern network_t net;
extern long __real_read_min(network_t *);
extern arc_t *__real_primal_bea_mpp(long, arc_t *, arc_t *, cost_t *);
extern arc_t *mcf_invoke(long, arc_t *, arc_t *, cost_t *, node_t *, node_t *);
extern cost_t mcf_result;

/* The ordinary reader has already normalized signs and initialization
 * costs. Preserve its RV64 fields; no process pointers cross runs. */
typedef struct
{
    long n, trips, m, m_org, max_m, max_new_m;
} Shape;
struct Node
{
    int number, time;
    flow_t flow;
};
struct Arc
{
    int tail, head, ident, reserved;
    cost_t cost, original;
};
struct Result
{
    long arc;
    cost_t cost;
};

static struct Result results[RUN_CALLS];
static int count;
static struct Node nodes[11972];
static struct Arc arcs[102404];

static void
require(int ok)
{
    if (!ok) {
        exit(73);
    }
}

long
__wrap_read_min(network_t *n)
{
#ifdef CAPTURE
    require(__real_read_min(n) == 0);
    Shape shape = {n->n, n->n_trips, n->m, n->m_org, n->max_m, n->max_new_m};
    require(n->n == 11971 && n->m == 102404);
    for (long i = 0; i <= n->n; i++) {
        node_t *p = n->nodes + i;
        nodes[i] = (struct Node){p->number, p->time, p->flow};
    }
    for (long i = 0; i < n->m; i++) {
        arc_t *p = n->arcs + i;
        arcs[i] = (struct Arc){
            p->tail - n->nodes, p->head - n->nodes, p->ident, 0, p->cost,
            p->org_cost};
    }
    FILE *out = fopen("graph.bin", "wb");
    require(out && fwrite(&shape, sizeof(shape), 1, out) == 1);
    require(fwrite(nodes, sizeof(nodes), 1, out) == 1);
    require(fwrite(arcs, sizeof(arcs), 1, out) == 1 && fclose(out) == 0);
#else
    Shape shape;
    FILE *in = fopen(n->inputfile, "rb");
    require(in && fread(&shape, sizeof(shape), 1, in) == 1);
    require(fread(nodes, sizeof(nodes), 1, in) == 1);
    require(fread(arcs, sizeof(arcs), 1, in) == 1);
    require(fgetc(in) == EOF && !ferror(in) && fclose(in) == 0);
    require(shape.n == 11971 && shape.trips == 5985 && shape.m == 102404);
    require(shape.m_org == 84449 && shape.max_m >= shape.m);
    n->n = shape.n;
    n->n_trips = shape.trips;
    n->m = shape.m;
    n->m_org = shape.m_org;
    n->max_m = shape.max_m;
    n->max_new_m = shape.max_new_m;
    n->max_residual_new_m = n->max_m - n->m;
    n->nodes = calloc(n->n + 1, sizeof(node_t));
    n->dummy_arcs = calloc(n->n, sizeof(arc_t));
    n->arcs = calloc(n->max_m, sizeof(arc_t));
    require(n->nodes && n->dummy_arcs && n->arcs);
    n->stop_nodes = n->nodes + n->n + 1;
    n->stop_dummy = n->dummy_arcs + n->n;
    n->stop_arcs = n->arcs + n->m;
    for (long i = 0; i <= n->n; i++) {
        node_t *p = n->nodes + i;
        p->number = nodes[i].number;
        p->time = nodes[i].time;
        p->flow = nodes[i].flow;
    }
    for (long i = 0; i < n->m; i++) {
        arc_t *p = n->arcs + i;
        require((unsigned)arcs[i].tail <= n->n &&
                (unsigned)arcs[i].head <= n->n);
        p->tail = n->nodes + arcs[i].tail;
        p->head = n->nodes + arcs[i].head;
        p->ident = arcs[i].ident;
        p->cost = arcs[i].cost;
        p->org_cost = arcs[i].original;
        p->nextout = p->tail->firstout;
        p->nextin = p->head->firstin;
        p->tail->firstout = p;
        p->head->firstin = p;
    }
#endif
    return 0;
}

arc_t *
__wrap_primal_bea_mpp(long m, arc_t *a, arc_t *stop, cost_t *out)
{
    require(m == net.m && a == net.arcs && stop == net.stop_arcs);
#ifdef CAPTURE
    arc_t *selected = __real_primal_bea_mpp(m, a, stop, out);
#else
    mcf_result = LONG_MIN;
    arc_t *selected =
        mcf_invoke(m, a, stop, &mcf_result, net.nodes, net.stop_nodes);
    require(mcf_result != LONG_MIN);
    *out = mcf_result;
#endif
    require(selected && (uintptr_t)selected >= (uintptr_t)a &&
            (uintptr_t)selected < (uintptr_t)stop);
    require(!(((uintptr_t)selected - (uintptr_t)a) % sizeof(arc_t)));
    results[count++] = (struct Result){selected - a, *out};
    if (count == RUN_CALLS) {
        FILE *f = fopen("selected.bin", "wb");
        require(f && fwrite(results, sizeof(results), 1, f) == 1 &&
                fclose(f) == 0);
        exit(0);
    }
    return selected;
}
