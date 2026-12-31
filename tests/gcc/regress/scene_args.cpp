// Regression input for the pdp11 backend (tests/test_gcc_backend.py): powertoys stackpp scene.cpp, preprocessed.
// At -Os without -fno-defer-pop this function read its arguments from SP after an unpopped push.
extern "C" {
enum action {
    ACT_NONE, ACT_LEFT, ACT_RIGHT, ACT_TURN, ACT_SOFT, ACT_DROP,
    ACT_PAUSE, ACT_RESTART, ACT_REFRESH, ACT_QUIT, ACT_TICK
};
struct game {
    unsigned char field[20][10];
    unsigned char bag[7];
    int remaining;
    unsigned long random;
    unsigned long score;
    unsigned long lines;
    int piece, next, rotation, x, y;
    int paused, over;
};
void gmstrt(struct game *, unsigned long);
void gmact(struct game *, enum action);
void gmview(const struct game *, unsigned char [20][10]);
int gmshap(int, int, int, int);
unsigned long gmlvl(const struct game *);
int gmper(const struct game *);
}
class Sink {
public:
    virtual ~Sink();
    virtual bool write(const char *bytes, unsigned count) = 0;
};
class Display {
public:
    enum Slot { Score, Level, Rows };
    enum Status { Running, Paused, Over };
    virtual ~Display();
    virtual void begin(bool reset) = 0;
    virtual void end() = 0;
    virtual void frame() = 0;
    virtual void cell(int x, int y, int color) = 0;
    virtual void clearNext() = 0;
    virtual void nextCell(int x, int y, int color) = 0;
    virtual void value(Slot slot, unsigned long n) = 0;
    virtual void status(Status s) = 0;
    virtual bool failed() const = 0;
};
class Canvas {
public:
    virtual ~Canvas();
    virtual bool define(int color, const char *name) = 0;
    virtual bool fill(int x, int y, int w, int h, int color) = 0;
    virtual bool text(int x, int y, const char *s, int color) = 0;
    virtual bool flush() = 0;
};
Display *makeVt100Display(Sink &sink);
Display *makeRegisDisplay(Sink &sink);
Display *makeX11Display(Canvas &canvas);
class Scene {
public:
    explicit Scene(Display &d) : d_(d), valid_(false), score_(0), lines_(0), next_(0), status_(0) {}
    void invalidate();
    bool draw(const struct game &g);
private:
    Display &d_;
    bool valid_;
    unsigned char field_[20][10];
    unsigned long score_, lines_;
    int next_, status_;
};
class Input {
public:
    enum Event { Key = 1, Tick = 2 };
    virtual ~Input();
    virtual bool post() = 0;
    virtual int wait() = 0;
    virtual bool key(unsigned char &byte) = 0;
    virtual bool arm(int ms) = 0;
    virtual bool stop() = 0;
};
Sink::~Sink() {}
Display::~Display() {}
Input::~Input() {}
Canvas::~Canvas() {}
namespace { const int colors[] = {0, 1, 2, 3, 4, 5, 6, 8}; }
void Scene::invalidate() { valid_ = false; }
bool Scene::draw(const struct game &g)
{
    unsigned char field[20][10];
    gmview(&g, field);
    int status = g.over ? Display::Over : g.paused ? Display::Paused : Display::Running;
    bool same = valid_ && g.lines == lines_ && g.score == score_ && g.next == next_ && status == status_;
    if (same)
        for (int y = 0; same && y < 20; ++y)
            for (int x = 0; x < 10; ++x)
                if (field[y][x] != field_[y][x]) { same = false; break; }
    if (same)
        return true;
    d_.begin(!valid_);
    if (!valid_)
        d_.frame();
    for (int y = 0; y < 20; ++y)
        for (int x = 0; x < 10; ++x) {
            int c = field[y][x];
            if (valid_ ? c != field_[y][x] : c != 0)
                d_.cell(x, y, colors[c]);
        }
    if (!valid_ || g.next != next_) {
        d_.clearNext();
        for (int y = 0; y < 4; ++y)
            for (int x = 0; x < 4; ++x)
                if (gmshap(g.next, 0, x, y))
                    d_.nextCell(x, y, colors[g.next + 1]);
    }
    if (!valid_ || g.score != score_)
        d_.value(Display::Score, g.score);
    if (!valid_ || g.lines != lines_) {
        d_.value(Display::Level, gmlvl(&g));
        d_.value(Display::Rows, g.lines);
    }
    if (!valid_ || status != status_)
        d_.status((Display::Status)status);
    d_.end();
    if (d_.failed()) { valid_ = false; return false; }
    for (int y = 0; y < 20; ++y)
        for (int x = 0; x < 10; ++x)
            field_[y][x] = field[y][x];
    score_ = g.score; lines_ = g.lines; next_ = g.next; status_ = status; valid_ = true;
    return true;
}
