/* interception-tools filter that takes microswitch bounce back out of a mouse
 * button stream. See README.md for the rule and how to pick thresholds. */

#include <errno.h>
#include <linux/input.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/time.h>
#include <unistd.h>

/* --buttons takes any EV_KEY code; the default is still BTN_LEFT. */
#define FIRST_BUTTON_CODE 0
#define BUTTON_SLOT_COUNT (KEY_MAX + 1)

struct buttonState {
    int isDebounced;
    int64_t lastPressUs;
    int hasPendingRelease;
    struct input_event pendingRelease;
    int64_t pendingDeadlineUs;
};

static struct buttonState buttonStates[BUTTON_SLOT_COUNT];
static int64_t holdUs = 70 * 1000;
static int64_t shortSegmentUs = 80 * 1000;
static int reportIsDirty = 0;

static int64_t nowInMicroseconds(void) {
    struct timeval currentTime;
    gettimeofday(&currentTime, NULL);
    return (int64_t)currentTime.tv_sec * 1000000 + currentTime.tv_usec;
}

static struct buttonState *stateForCode(uint16_t code) {
    if ((unsigned)code - FIRST_BUTTON_CODE >= BUTTON_SLOT_COUNT)
        return NULL;
    struct buttonState *state = &buttonStates[code - FIRST_BUTTON_CODE];
    return state->isDebounced ? state : NULL;
}

static int readEvent(struct input_event *event) {
    size_t bytesRead = 0;
    while (bytesRead < sizeof *event) {
        ssize_t chunk =
            read(STDIN_FILENO, (char *)event + bytesRead, sizeof *event - bytesRead);
        if (chunk == 0)
            return 0;
        if (chunk < 0) {
            if (errno == EINTR)
                continue;
            return -1;
        }
        bytesRead += (size_t)chunk;
    }
    return 1;
}

static int writeEvent(const struct input_event *event) {
    size_t bytesWritten = 0;
    while (bytesWritten < sizeof *event) {
        ssize_t chunk = write(STDOUT_FILENO, (const char *)event + bytesWritten,
                              sizeof *event - bytesWritten);
        if (chunk < 0) {
            if (errno == EINTR)
                continue;
            return -1;
        }
        bytesWritten += (size_t)chunk;
    }
    return 0;
}

static void emitEvent(const struct input_event *event) {
    if (writeEvent(event) < 0)
        exit(EXIT_FAILURE);
    reportIsDirty = !(event->type == EV_SYN && event->code == SYN_REPORT);
}

static void emitSyncReport(int64_t timestampUs) {
    struct input_event syncEvent;
    memset(&syncEvent, 0, sizeof syncEvent);
    syncEvent.time.tv_sec = (time_t)(timestampUs / 1000000);
    syncEvent.time.tv_usec = (suseconds_t)(timestampUs % 1000000);
    syncEvent.type = EV_SYN;
    syncEvent.code = SYN_REPORT;
    emitEvent(&syncEvent);
}

/* Closing the report in flight first keeps a late release from splitting it. */
static void releasePending(struct buttonState *state, int64_t timestampUs) {
    if (reportIsDirty)
        emitSyncReport(timestampUs);
    state->pendingRelease.time.tv_sec = (time_t)(timestampUs / 1000000);
    state->pendingRelease.time.tv_usec = (suseconds_t)(timestampUs % 1000000);
    state->hasPendingRelease = 0;
    emitEvent(&state->pendingRelease);
    emitSyncReport(timestampUs);
}

static void flushExpiredReleases(int64_t timestampUs) {
    for (int slot = 0; slot < BUTTON_SLOT_COUNT; slot++) {
        struct buttonState *state = &buttonStates[slot];
        if (state->hasPendingRelease && timestampUs >= state->pendingDeadlineUs)
            releasePending(state, timestampUs);
    }
}

static void flushAllReleases(int64_t timestampUs) {
    for (int slot = 0; slot < BUTTON_SLOT_COUNT; slot++)
        if (buttonStates[slot].hasPendingRelease)
            releasePending(&buttonStates[slot], timestampUs);
}

static int pollTimeoutInMs(int64_t timestampUs) {
    int64_t earliestDeadlineUs = -1;
    for (int slot = 0; slot < BUTTON_SLOT_COUNT; slot++) {
        struct buttonState *state = &buttonStates[slot];
        if (!state->hasPendingRelease)
            continue;
        if (earliestDeadlineUs < 0 || state->pendingDeadlineUs < earliestDeadlineUs)
            earliestDeadlineUs = state->pendingDeadlineUs;
    }
    if (earliestDeadlineUs < 0)
        return -1;
    int64_t remainingUs = earliestDeadlineUs - timestampUs;
    if (remainingUs <= 0)
        return 0;
    return (int)((remainingUs + 999) / 1000);
}

static void handleEvent(const struct input_event *event, int64_t timestampUs) {
    if (event->type == EV_SYN && event->code == SYN_REPORT) {
        if (reportIsDirty)
            emitEvent(event);
        return;
    }

    struct buttonState *state =
        event->type == EV_KEY ? stateForCode(event->code) : NULL;
    if (state == NULL) {
        emitEvent(event);
        return;
    }

    if (event->value == 1) {
        /* The button never really came up, so drop the withheld release too. */
        if (state->hasPendingRelease) {
            state->hasPendingRelease = 0;
            state->lastPressUs = timestampUs;
            return;
        }
        state->lastPressUs = timestampUs;
        emitEvent(event);
        return;
    }

    if (event->value == 0) {
        if (state->lastPressUs > 0 && timestampUs - state->lastPressUs < shortSegmentUs) {
            state->pendingRelease = *event;
            state->pendingDeadlineUs = timestampUs + holdUs;
            state->hasPendingRelease = 1;
            return;
        }
        emitEvent(event);
        return;
    }

    emitEvent(event);
}

static int parseButtonList(const char *list) {
    char *editable = strdup(list);
    if (editable == NULL)
        return -1;
    int parsedAny = 0;
    for (char *token = strtok(editable, ","); token; token = strtok(NULL, ",")) {
        char *end = NULL;
        long code = strtol(token, &end, 0);
        if (end == token || *end != '\0' || code < FIRST_BUTTON_CODE ||
            code >= FIRST_BUTTON_CODE + BUTTON_SLOT_COUNT) {
            free(editable);
            return -1;
        }
        buttonStates[code - FIRST_BUTTON_CODE].isDebounced = 1;
        parsedAny = 1;
    }
    free(editable);
    return parsedAny ? 0 : -1;
}

static void printUsage(const char *programName) {
    fprintf(stderr,
            "usage: %s [--hold-ms N] [--short-ms N] [--buttons CODE[,CODE...]]\n"
            "\n"
            "  --hold-ms N    withhold a suspect release this long (default 70)\n"
            "  --short-ms N   a release within this long of its press is suspect\n"
            "                 (default 80; raise it to treat every release as\n"
            "                 suspect, at the cost of --hold-ms of latency)\n"
            "  --buttons L    evdev codes to debounce (default 272, BTN_LEFT)\n",
            programName);
}

int main(int argc, char **argv) {
    const char *buttonList = "272";

    for (int argumentIndex = 1; argumentIndex < argc; argumentIndex++) {
        const char *argument = argv[argumentIndex];
        int hasValue = argumentIndex + 1 < argc;
        if (!strcmp(argument, "--hold-ms") && hasValue) {
            holdUs = atoll(argv[++argumentIndex]) * 1000;
        } else if (!strcmp(argument, "--short-ms") && hasValue) {
            shortSegmentUs = atoll(argv[++argumentIndex]) * 1000;
        } else if (!strcmp(argument, "--buttons") && hasValue) {
            buttonList = argv[++argumentIndex];
        } else {
            printUsage(argv[0]);
            return EXIT_FAILURE;
        }
    }

    if (holdUs <= 0 || shortSegmentUs <= 0 || parseButtonList(buttonList) < 0) {
        printUsage(argv[0]);
        return EXIT_FAILURE;
    }

    setbuf(stdin, NULL);
    setbuf(stdout, NULL);

    for (;;) {
        int64_t timestampUs = nowInMicroseconds();
        struct pollfd pollDescriptor = {.fd = STDIN_FILENO, .events = POLLIN};
        int readyCount = poll(&pollDescriptor, 1, pollTimeoutInMs(timestampUs));
        if (readyCount < 0) {
            if (errno == EINTR)
                continue;
            break;
        }

        timestampUs = nowInMicroseconds();
        flushExpiredReleases(timestampUs);
        if (readyCount == 0)
            continue;

        struct input_event event;
        int readResult = readEvent(&event);
        if (readResult <= 0)
            break;
        handleEvent(&event, nowInMicroseconds());
    }

    flushAllReleases(nowInMicroseconds());
    return EXIT_SUCCESS;
}
