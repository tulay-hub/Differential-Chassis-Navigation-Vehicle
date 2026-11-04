/* Process-scoped OGRE 1.12 workaround for headless Xorg with zero RandR modes.
 * OGRE's GLX support falls back to DisplayWidth/DisplayHeight when RANDR is
 * unavailable. Keep every other extension, including GLX, unchanged.
 * This library is preloaded only by start_lidar_view.py's headless RViz child.
 */
#define _GNU_SOURCE
#include <dlfcn.h>
#include <string.h>

typedef int (*query_extension_fn)(void *, const char *, int *, int *, int *);

int XQueryExtension(void *display, const char *name,
                    int *opcode, int *first_event, int *first_error)
{
    if (name && strcmp(name, "RANDR") == 0) {
        if (opcode) *opcode = 0;
        if (first_event) *first_event = 0;
        if (first_error) *first_error = 0;
        return 0;
    }
    query_extension_fn query = (query_extension_fn)dlsym(RTLD_NEXT, "XQueryExtension");
    return query ? query(display, name, opcode, first_event, first_error) : 0;
}
