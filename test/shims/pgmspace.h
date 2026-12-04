// Host stand-in for <pgmspace.h>: on a PC, "program memory" is ordinary memory.
#pragma once
#include <string.h>
#ifndef PROGMEM
#define PROGMEM
#endif
#define memcpy_P memcpy
