/*
 * cs5463_isr.c — Python C extension for CS5463 waveform capture.
 *
 * Captures instantaneous current and voltage samples from the CS5463 by
 * polling the Status register via SPI to detect the E0 (sample-ready) flag.
 * No GPIO interrupt handling required — avoids sysfs permission issues.
 *
 * Hardware:
 *   SPI device : /dev/spidev0.0  at 2 MHz, mode 0
 *
 * Sampling protocol:
 *   1. Clear status, start continuous conversions, settle 5 ms
 *   2. Tight-poll Status register for E0 bit (bit 20 = 0x100000)
 *      ~100 µs sleep between polls → ~10k checks/s >> 4000 Hz sample rate
 *   3. On each E0: read InstCurrent + InstVoltage + clear status (9-byte burst)
 *   4. After max_samples collected: poll Status for DRDY (bit 23 = 0x800000)
 *   5. Halt conversions, return samples
 *
 * Python usage:
 *   import cs5463_isr
 *   cs5463_isr.init("/dev/spidev0.0", 2000000)
 *   i_raw, v_raw, ts_ns = cs5463_isr.read_waveform(500, 3000)
 *   cs5463_isr.close()
 *
 * Scaling (done in Python):
 *   i_inst_A = (i_raw / 0x7FFFFF) * i_factor
 *   v_inst_V = (v_raw / 0x7FFFFF) * v_factor
 */

#define PY_SSIZE_T_CLEAN
#include <Python.h>

#include <errno.h>
#include <fcntl.h>
#include <linux/spi/spidev.h>
#include <stdint.h>
#include <string.h>
#include <sys/ioctl.h>
#include <time.h>
#include <unistd.h>

/* ── limits ──────────────────────────────────────────────────────────────── */

#define MAX_SAMPLES  4000

/* ── CS5463 constants ────────────────────────────────────────────────────── */

/* Status register bits (read address = 0x1E) */
#define STATUS_E0    0x100000u   /* bit 20: sample output ready  */
#define STATUS_DRDY  0x800000u   /* bit 23: computation cycle done */

/* SPI command bytes */
#define CMD_START_CONV   0xE8   /* start continuous conversions */
#define CMD_HALT         0xA0   /* halt conversions             */

/* Register addresses */
#define REG_RD_STATUS    0x1E   /* read  Status register 15     */
#define REG_WR_STATUS    0x5E   /* write Status (= 0x40|0x1E), clears flags */
#define REG_RD_CYCLE_CNT 0x0A   /* read  CycleCount register 5  */
#define REG_RD_INST_I    0x0E   /* read  InstCurrent register 7 */
#define REG_RD_INST_V    0x10   /* read  InstVoltage register 8 */

/* ── module state ────────────────────────────────────────────────────────── */

static int      s_spi_fd    = -1;
static uint32_t s_spi_speed = 2000000;

static int32_t  s_i_raw[MAX_SAMPLES];
static int32_t  s_v_raw[MAX_SAMPLES];
static int64_t  s_ts_ns[MAX_SAMPLES];

/* ── SPI helper ──────────────────────────────────────────────────────────── */

static int spi_xfer(uint8_t *buf, int len)
{
    struct spi_ioc_transfer tr;
    memset(&tr, 0, sizeof(tr));
    tr.tx_buf        = (unsigned long)buf;
    tr.rx_buf        = (unsigned long)buf;
    tr.len           = (uint32_t)len;
    tr.speed_hz      = s_spi_speed;
    tr.bits_per_word = 8;
    tr.delay_usecs   = 0;
    return ioctl(s_spi_fd, SPI_IOC_MESSAGE(1), &tr);
}

/* ── monotonic time helpers ──────────────────────────────────────────────── */

static inline int64_t now_ns(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (int64_t)t.tv_sec * 1000000000LL + t.tv_nsec;
}

/* ── Python functions ────────────────────────────────────────────────────── */

/*
 * init(spi_dev="/dev/spidev0.0", spi_speed=2000000)
 * Opens the SPI device and configures speed/mode.
 */
static PyObject *py_init(PyObject *self, PyObject *args)
{
    const char *spi_dev   = "/dev/spidev0.0";
    int         spi_speed = 2000000;

    if (!PyArg_ParseTuple(args, "|si", &spi_dev, &spi_speed))
        return NULL;

    if (s_spi_fd >= 0) { close(s_spi_fd); s_spi_fd = -1; }

    s_spi_fd = open(spi_dev, O_RDWR);
    if (s_spi_fd < 0) {
        PyErr_Format(PyExc_OSError, "Cannot open %s: %s", spi_dev, strerror(errno));
        return NULL;
    }

    uint8_t  mode  = 0;
    uint8_t  bits  = 8;
    uint32_t speed = (uint32_t)spi_speed;
    ioctl(s_spi_fd, SPI_IOC_WR_MODE,          &mode);
    ioctl(s_spi_fd, SPI_IOC_WR_BITS_PER_WORD, &bits);
    ioctl(s_spi_fd, SPI_IOC_WR_MAX_SPEED_HZ,  &speed);
    s_spi_speed = speed;

    Py_RETURN_NONE;
}

/*
 * read_waveform(max_samples=500, timeout_ms=3000)
 *
 * Blocking. Collects up to max_samples instantaneous I/V pairs by polling
 * the CS5463 Status register for the E0 (sample-ready) flag.
 *
 * Returns (i_raw_list, v_raw_list, ts_ns_list) — signed 24-bit integers.
 * Scale: i_A = i_raw / 0x7FFFFF * i_factor
 *        v_V = v_raw / 0x7FFFFF * v_factor
 */
static PyObject *py_read_waveform(PyObject *self, PyObject *args)
{
    int max_samples = 500;
    int timeout_ms  = 3000;

    if (!PyArg_ParseTuple(args, "|ii", &max_samples, &timeout_ms))
        return NULL;

    if (s_spi_fd < 0) {
        PyErr_SetString(PyExc_RuntimeError, "cs5463_isr not initialized — call init() first");
        return NULL;
    }

    if (max_samples < 1)           max_samples = 1;
    if (max_samples > MAX_SAMPLES) max_samples = MAX_SAMPLES;

    /* cap to actual CycleCount */
    {
        uint8_t cc[4] = { REG_RD_CYCLE_CNT, 0xFF, 0xFF, 0xFF };
        spi_xfer(cc, 4);
        int cycle_count = ((int)(uint8_t)cc[1] << 16)
                        | ((int)(uint8_t)cc[2] <<  8)
                        |  (int)(uint8_t)cc[3];
        if (cycle_count > 0 && max_samples > cycle_count)
            max_samples = cycle_count;
    }

    /* ── Phase 0: clear status, start conversions, settle ── */
    {
        uint8_t clr[4]   = { REG_WR_STATUS, 0xFF, 0xFF, 0xFF };
        uint8_t start[1] = { CMD_START_CONV };
        spi_xfer(clr,   4);
        spi_xfer(start, 1);
        usleep(5000);   /* 5 ms for ADC filters to settle */
        spi_xfer(clr,   4);
    }

    /* ── Phase 1: collect samples by polling E0 in Status register ── */
    int64_t deadline = now_ns() + (int64_t)timeout_ms * 1000000LL;
    int64_t t0       = 0;
    int     n        = 0;

    while (n < max_samples) {
        if (now_ns() >= deadline)
            break;

        /* Poll status register (4-byte read) */
        uint8_t sx[4] = { REG_RD_STATUS, 0xFF, 0xFF, 0xFF };
        spi_xfer(sx, 4);
        uint32_t status = ((uint32_t)(uint8_t)sx[1] << 16)
                        | ((uint32_t)(uint8_t)sx[2] <<  8)
                        |  (uint32_t)(uint8_t)sx[3];

        if (!(status & STATUS_E0)) {
            usleep(100);   /* 100 µs; at 4000 Hz this gives ~2.5 checks/sample */
            continue;
        }

        /*
         * E0 set: read InstCurrent + InstVoltage + clear status in one 9-byte burst.
         *
         *   tx: [0x0E][0xFF][0xFF][0xFF][0x10][0x5E][0xFF][0xFF][0xFF]
         *   rx:  [ ? ][I2 ][I1 ][I0 ][ ? ][V2 ][V1 ][V0 ][ ? ]
         */
        uint8_t tx[9] = {
            REG_RD_INST_I, 0xFF, 0xFF, 0xFF,   /* read InstCurrent */
            REG_RD_INST_V,                      /* read InstVoltage cmd */
            REG_WR_STATUS, 0xFF, 0xFF, 0xFF,    /* clear all status flags */
        };
        spi_xfer(tx, 9);

        int64_t ts = now_ns();
        if (n == 0) t0 = ts;

        /* decode 2's-complement 24-bit */
        int32_t i_raw = ((int32_t)(uint8_t)tx[1] << 16)
                      | ((int32_t)(uint8_t)tx[2] <<  8)
                      |  (int32_t)(uint8_t)tx[3];
        if (i_raw & 0x800000) i_raw -= 0x1000000;

        int32_t v_raw = ((int32_t)(uint8_t)tx[5] << 16)
                      | ((int32_t)(uint8_t)tx[6] <<  8)
                      |  (int32_t)(uint8_t)tx[7];
        if (v_raw & 0x800000) v_raw -= 0x1000000;

        s_i_raw[n] = i_raw;
        s_v_raw[n] = v_raw;
        s_ts_ns[n] = ts - t0;
        n++;
    }

    /* ── Phase 2: wait for DRDY (computation cycle complete) ── */
    /* Re-arm deadline: computation cycle takes ~1 s, give generous margin */
    deadline = now_ns() + (int64_t)timeout_ms * 1000000LL;

    while (1) {
        if (now_ns() >= deadline) break;

        uint8_t sx[4] = { REG_RD_STATUS, 0xFF, 0xFF, 0xFF };
        spi_xfer(sx, 4);
        uint32_t status = ((uint32_t)(uint8_t)sx[1] << 16)
                        | ((uint32_t)(uint8_t)sx[2] <<  8)
                        |  (uint32_t)(uint8_t)sx[3];
        if (status & STATUS_DRDY) break;

        usleep(1000);   /* 1 ms between DRDY checks */
    }

    /* ── Cleanup ── */
    {
        uint8_t clr[4]  = { REG_WR_STATUS, 0xFF, 0xFF, 0xFF };
        uint8_t halt[1] = { CMD_HALT };
        spi_xfer(clr,  4);
        spi_xfer(halt, 1);
    }

    /* ── Build Python return value ── */
    PyObject *i_list  = PyList_New(n);
    PyObject *v_list  = PyList_New(n);
    PyObject *ts_list = PyList_New(n);
    if (!i_list || !v_list || !ts_list) {
        Py_XDECREF(i_list);
        Py_XDECREF(v_list);
        Py_XDECREF(ts_list);
        return PyErr_NoMemory();
    }
    for (int k = 0; k < n; k++) {
        PyList_SET_ITEM(i_list,  k, PyLong_FromLong((long)s_i_raw[k]));
        PyList_SET_ITEM(v_list,  k, PyLong_FromLong((long)s_v_raw[k]));
        PyList_SET_ITEM(ts_list, k, PyLong_FromLongLong((long long)s_ts_ns[k]));
    }
    return Py_BuildValue("(NNN)", i_list, v_list, ts_list);
}

/*
 * close()
 * Closes the SPI file descriptor.
 */
static PyObject *py_close(PyObject *self, PyObject *args)
{
    if (s_spi_fd >= 0) {
        /* Ensure conversions are halted */
        uint8_t halt[1] = { CMD_HALT };
        spi_xfer(halt, 1);
        close(s_spi_fd);
        s_spi_fd = -1;
    }
    Py_RETURN_NONE;
}

/* ── module wiring ───────────────────────────────────────────────────────── */

static PyMethodDef methods[] = {
    { "init",          py_init,          METH_VARARGS,
      "init(spi_dev='/dev/spidev0.0', spi_speed=2000000)\n"
      "Open SPI device for waveform capture." },
    { "read_waveform", py_read_waveform, METH_VARARGS,
      "read_waveform(max_samples=500, timeout_ms=3000) -> (i_raw, v_raw, ts_ns)\n"
      "Blocking SPI-poll capture. Returns three lists of signed 24-bit ints." },
    { "close",         py_close,         METH_VARARGS,
      "close()\nHalt conversions and release SPI resource." },
    { NULL, NULL, 0, NULL },
};

static struct PyModuleDef moduledef = {
    PyModuleDef_HEAD_INIT,
    "cs5463_isr",
    "CS5463 waveform capture via SPI status-register polling.",
    -1,
    methods,
};

PyMODINIT_FUNC PyInit_cs5463_isr(void)
{
    return PyModule_Create(&moduledef);
}
