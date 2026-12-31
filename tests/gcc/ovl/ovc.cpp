// An overlay segment that throws: the exception leaves it, destroying its local, and is caught in the root.
struct Guard { int *count; ~Guard() { ++*count; } };
void thrower(int *count) { Guard g = { count }; throw 5; }
