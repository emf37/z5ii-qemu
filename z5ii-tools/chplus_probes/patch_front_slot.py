#!/usr/bin/env python3
"""Add the opt-in event1508-front-slot-model to the Z5II QEMU lab.

The Z5II 120 firmware's event1508 worker enables a slot bit in 0x15080044,
writes mode 3 to the slot's front channel (0x1508008c + 4*(slot+2)) and waits
for the slot's pending bit in 0x15080048; its runner then W1Cs the bit and
calls the slot callback. The model only produces pending bits 0/1 from the
timing ticks, so slot 9 (channel 11), whose callback raises the C5E handshake
flag through event 0x4190301, never completes. This model completes a mode-3
one-shot one timing period later, for the channels in
event1508-front-slot-channels only (default "11": slots 4/5/13/14 are armed
during boot and completing them there derails the boot).

CRLF-safe: z9lab.c is CRLF in the working tree. Each replacement must match
exactly once.
"""
import sys

Z = sys.argv[1] if len(sys.argv) > 1 else "/home/build/qemu/hw/arm/nikon-z63-z9lab.c"

MODEL_FUNCS = r'''static void event_channel_update_irq(NikonZ9State *s)
{
    if (s->event_channel_irq) {
        qemu_set_irq(s->event_channel_irq, s->event1508_channel_model &&
                     (s->event_pending_1508 & s->event_mask_1508));
    }
    event_front_boundary_update(s);
    primary_capture_deferred_try(s);
}

/* Z5II 120 firmware: the event1508 worker (object 0xA0280D8C8, its state
 * is the 15080000 register file) enables a slot bit in +44, writes mode 3
 * to the slot's front channel (+8c + 4*(slot+2)) and waits for the slot's
 * pending bit in +48; the runner W1Cs that bit and calls the slot
 * callback. Nothing produces those bits beyond the timing-model bits 0/1
 * (channels 2/3), so e.g. slot 9 (channel 11), whose callback raises the
 * C5E handshake flag through event 0x4190301, never completes. This opt-in
 * completes a mode-3 one-shot one timing period after the write, for the
 * channels in event1508-front-slot-channels only (default 11: slots
 * 4/5/13/14 are armed during boot and completing them there derails the
 * boot). A functional timing assumption, not measured sensor signalling. */
static void event1508_front_slot_tick(void *opaque)
{
    NikonZ9State *s = opaque;
    uint32_t bits = s->event1508_front_slot_scheduled;
    s->event1508_front_slot_scheduled = 0;
    if (!bits || !s->event1508_front_slot_model) { return; }
    s->event_pending_1508 |= bits;
    s->event1508_front_slot_completions += ctpop32(bits);
    fprintf(stderr, "Z9_1508_FRONT_SLOT complete ns=%" PRId64 " slots=%x pending=%x mask=%x\n",
            qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL), bits, s->event_pending_1508, s->event_mask_1508);
    event_channel_update_irq(s);
}

static void event1508_front_slot_mode(NikonZ9State *s, unsigned channel,
                                      uint32_t value)
{
    uint32_t channels = s->event1508_front_slot_channels ? s->event1508_front_slot_channels : (1u << 11);
    if (!s->event1508_front_slot_model || channel < 4 || channel > 16 ||
        !((channels >> channel) & 1)) { return; }
    uint32_t bit = 1u << (channel - 2);
    if (value == 3) {
        if (!(s->event_mask_1508 & bit)) {
            fprintf(stderr, "Z9_1508_FRONT_SLOT skip ch=%u slot=%u: bit not enabled in +44 (mask=%x)\n",
                    channel, channel - 2, s->event_mask_1508);
            return;
        }
        if (!s->event1508_front_slot_timer) {
            s->event1508_front_slot_timer = timer_new_ns(QEMU_CLOCK_VIRTUAL, event1508_front_slot_tick, s);
        }
        if (!(s->event1508_front_slot_scheduled & bit)) {
            s->event1508_front_slot_requests++;
        }
        s->event1508_front_slot_scheduled |= bit;
        timer_mod(s->event1508_front_slot_timer,
                  qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL) + (s->event_timing_period_ns ? s->event_timing_period_ns : 33333333));
        fprintf(stderr, "Z9_1508_FRONT_SLOT arm ns=%" PRId64 " ch=%u slot=%u\n",
                qemu_clock_get_ns(QEMU_CLOCK_VIRTUAL), channel, channel - 2);
    } else if (value == 0 && (s->event1508_front_slot_scheduled & bit)) {
        s->event1508_front_slot_scheduled &= ~bit;
        if (!s->event1508_front_slot_scheduled) { timer_del(s->event1508_front_slot_timer); }
    }
}

static bool get_event1508_front_slot_model(Object *obj, Error **errp)
{
    return NIKON_Z9_LAB(obj)->event1508_front_slot_model;
}

static void set_event1508_front_slot_model(Object *obj, bool value, Error **errp)
{
    NikonZ9State *s = NIKON_Z9_LAB(obj);
    s->event1508_front_slot_model = value;
}

static void set_event1508_front_slot_channels(Object *obj, const char *value, Error **errp)
{
    NikonZ9State *s = NIKON_Z9_LAB(obj);
    uint32_t mask = 0;
    const char *p = value;
    while (p && *p) {
        char *end;
        unsigned ch = strtoul(p, &end, 10);
        if (end == p || ch < 4 || ch > 16) {
            error_setg(errp, "event1508-front-slot-channels wants decimal channels 4..16, ',' or ':' separated");
            return;
        }
        mask |= 1u << ch;
        p = *end ? end + 1 : end;
    }
    if (!mask) {
        error_setg(errp, "event1508-front-slot-channels wants at least one channel");
        return;
    }
    s->event1508_front_slot_channels = mask;
}

static char *get_event1508_front_slot_channels(Object *obj, Error **errp)
{
    NikonZ9State *s = NIKON_Z9_LAB(obj);
    GString *out = g_string_new(NULL);
    for (unsigned ch = 4; ch <= 16; ch++) {
        if ((s->event1508_front_slot_channels >> ch) & 1) {
            g_string_append_printf(out, "%s%u", out->len ? "," : "", ch);
        }
    }
    return g_string_free(out, false);
}
'''

OLD_FUNCS = r'''static void event_channel_update_irq(NikonZ9State *s)
{
    if (s->event_channel_irq) {
        qemu_set_irq(s->event_channel_irq, s->event1508_channel_model &&
                     (s->event_pending_1508 & s->event_mask_1508));
    }
    event_front_boundary_update(s);
    primary_capture_deferred_try(s);
}
'''

def patch(path, pairs):
    raw = open(path, "rb").read()
    crlf = b"\r\n" in raw
    src = raw.replace(b"\r\n", b"\n").decode()
    for old, new in pairs:
        n = src.count(old)
        if n != 1:
            sys.exit("%s: expected 1 match, got %d for:\n%s" % (path, n, old[:200]))
        src = src.replace(old, new)
    out = src.encode()
    if crlf:
        out = out.replace(b"\n", b"\r\n")
    open(path, "wb").write(out)
    print("patched", path, len(pairs), "crlf" if crlf else "lf")

patch(Z, [
    # 1. state fields
    ("    uint64_t event_channel_inputs, event_channel_acks;\n",
     "    uint64_t event_channel_inputs, event_channel_acks;\n"
     "    bool event1508_front_slot_model;\n"
     "    uint32_t event1508_front_slot_channels;\n"
     "    QEMUTimer *event1508_front_slot_timer;\n"
     "    uint32_t event1508_front_slot_scheduled;\n"
     "    uint64_t event1508_front_slot_requests, event1508_front_slot_completions;\n"),
    # 2. model functions + properties, right after event_channel_update_irq
    (OLD_FUNCS, MODEL_FUNCS),
    # 3. evidence in the channel state JSON
    ("        \"\\\"irq\\\":%s,\\\"inputs\\\":%\" PRIu64 \",\\\"acks\\\":%\" PRIu64 \",\\\"timing_enabled\\\":%s,\"\n"
     "        \"\\\"timing_active\\\":%s,\\\"period_ns\\\":%\" PRIu64 \",\\\"ticks\\\":%\" PRIu64 \",\\\"pixel_bytes\\\":0}\",\n",
     "        \"\\\"irq\\\":%s,\\\"inputs\\\":%\" PRIu64 \",\\\"acks\\\":%\" PRIu64 \",\\\"timing_enabled\\\":%s,\"\n"
     "        \"\\\"timing_active\\\":%s,\\\"period_ns\\\":%\" PRIu64 \",\\\"ticks\\\":%\" PRIu64 \",\\\"pixel_bytes\\\":0,\"\n"
     "        \"\\\"front_slot_model\\\":%s,\\\"front_slot_channels\\\":%\" PRIu32 \",\\\"front_slot_requests\\\":%\" PRIu64 \",\"\n"
     "        \"\\\"front_slot_completions\\\":%\" PRIu64 \",\\\"front_slot_scheduled\\\":%u}\",\n"),
    ("        s->event1508_timing_model ? \"true\" : \"false\", s->event_timing_active ? \"true\" : \"false\",\n"
     "        s->event_timing_period_ns, s->event_timing_ticks);\n",
     "        s->event1508_timing_model ? \"true\" : \"false\", s->event_timing_active ? \"true\" : \"false\",\n"
     "        s->event_timing_period_ns, s->event_timing_ticks,\n"
     "        s->event1508_front_slot_model ? \"true\" : \"false\",\n"
     "        s->event1508_front_slot_channels,\n"
     "        s->event1508_front_slot_requests, s->event1508_front_slot_completions,\n"
     "        s->event1508_front_slot_scheduled);\n"),
    # 4. hook into the channel mode register write
    ("        event_secondary_timing_update(s);\n"
     "        primary_d980_single_mode(s, channel, previous, value);\n"
     "        if (s->event1508_front_model && value == 3) {\n",
     "        event_secondary_timing_update(s);\n"
     "        primary_d980_single_mode(s, channel, previous, value);\n"
     "        event1508_front_slot_mode(s, channel, value);\n"
     "        if (s->event1508_front_model && value == 3) {\n"),
    # 5. init sanity check + default channel list
    ("    if (s->event1508_channel_model && !s->bootstrap_fixtures) {\n"
     "        error_report(\"event1508-channel-model requires bootstrap-fixtures=on\");\n"
     "        exit(1);\n"
     "    }\n",
     "    if (s->event1508_channel_model && !s->bootstrap_fixtures) {\n"
     "        error_report(\"event1508-channel-model requires bootstrap-fixtures=on\");\n"
     "        exit(1);\n"
     "    }\n"
     "    if (s->event1508_front_slot_model && !s->event1508_channel_model) {\n"
     "        error_report(\"event1508-front-slot-model requires event1508-channel-model\");\n"
     "        exit(1);\n"
     "    }\n"
     "    if (!s->event1508_front_slot_channels) { s->event1508_front_slot_channels = 1u << 11; }\n"),
    # 6. class properties
    ("    object_class_property_add_bool(oc, \"event1508-channel-model\", get_event1508_channel_model, set_event1508_channel_model);\n",
     "    object_class_property_add_bool(oc, \"event1508-channel-model\", get_event1508_channel_model, set_event1508_channel_model);\n"
     "    object_class_property_add_bool(oc, \"event1508-front-slot-model\", get_event1508_front_slot_model, set_event1508_front_slot_model);\n"
     "    object_class_property_add_str(oc, \"event1508-front-slot-channels\", get_event1508_front_slot_channels, set_event1508_front_slot_channels);\n"),
    # 7. z63 machine: the z9lab object is created by z63_z9lab_new, not nikon_z9_init
    ("    s->compat = true;\n"
     "    s->ram_size = ram_size;\n",
     "    s->compat = true;\n"
     "    if (!s->event1508_front_slot_channels) { s->event1508_front_slot_channels = 1u << 11; }\n"
     "    s->ram_size = ram_size;\n"),
    # 8. free the timer
    ("    if (s->primary_d980_burst_timer) { timer_free(s->primary_d980_burst_timer); }\n",
     "    if (s->primary_d980_burst_timer) { timer_free(s->primary_d980_burst_timer); }\n"
     "    if (s->event1508_front_slot_timer) { timer_free(s->event1508_front_slot_timer); }\n"),
])
print("OK")
