// IntrusiveList<T, Tag>: a doubly linked list whose links are in the elements (T derives from ListNode<Tag>), so it never
// allocates.  A node knows whether it is linked and leaves its list when destroyed; removing is O(1).  Not synchronised.
#ifndef _RSX_LIST_H
#define _RSX_LIST_H
#include <rsx/base.h>

namespace rsx {

template <class Tag = void> class ListNode {
public:
    ListNode() : prev_(0), next_(0) {}
    ListNode(const ListNode &) = delete;
    ListNode &operator=(const ListNode &) = delete;
    ~ListNode() { unlink(); }
    bool linked() const { return next_ != 0; }
    void unlink()
    {
        if (next_) {
            prev_->next_ = next_;
            next_->prev_ = prev_;
            prev_ = next_ = 0;
        }
    }
private:
    template <class, class> friend class IntrusiveList;
    ListNode *prev_, *next_;
};

template <class T, class Tag = void> class IntrusiveList {
    typedef ListNode<Tag> Node;
public:
    IntrusiveList() { root_.prev_ = root_.next_ = &root_; }
    IntrusiveList(const IntrusiveList &) = delete;
    IntrusiveList &operator=(const IntrusiveList &) = delete;
    ~IntrusiveList() { clear(); }

    bool empty() const { return root_.next_ == &root_; }
    Size size() const { Size n = 0; for (const Node *p = root_.next_; p != &root_; p = p->next_) n++; return n; }
    void pushBack(T &t) { insertBefore(&root_, t); }
    void pushFront(T &t) { insertBefore(root_.next_, t); }
    void remove(T &t) { Node &n = t; if (n.linked()) n.unlink(); }
    T *front() { return empty() ? 0 : static_cast<T *>(root_.next_); }
    T *back() { return empty() ? 0 : static_cast<T *>(root_.prev_); }
    T *popFront() { T *t = front(); if (t) remove(*t); return t; }
    T *next(T &t) { return t.Node::next_ == &root_ ? 0 : static_cast<T *>(t.Node::next_); }
    void clear() { while (!empty()) root_.next_->unlink(); }

    class Iter {
    public:
        Iter(Node *n) : n_(n) {}
        T &operator*() const { return *static_cast<T *>(n_); }
        T *operator->() const { return static_cast<T *>(n_); }
        Iter &operator++() { n_ = n_->next_; return *this; }
        bool operator!=(const Iter &o) const { return n_ != o.n_; }
    private:
        Node *n_;
    };
    Iter begin() { return Iter(root_.next_); }
    Iter end() { return Iter(&root_); }
private:
    void insertBefore(Node *pos, T &t)
    {
        Node &n = t;
        if (n.linked())
            fail("IntrusiveList: node already linked");
        n.prev_ = pos->prev_;
        n.next_ = pos;
        pos->prev_->next_ = &n;
        pos->prev_ = &n;
    }
    Node root_;
};

}   // namespace rsx
#endif
