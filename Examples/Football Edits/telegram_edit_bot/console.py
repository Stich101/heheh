"""
CMD oynadagi barcha kiritishlar (input) uchun yagona boshqaruvchi.
Bitta thread stdin'ni o'qiydi, prompt kutayotgan joyga yetkazadi.
Prompt kutilmayotgan payt yozilgan buyruqlar (masalan: temp) idle handlerga boradi.
"""
import queue
import threading

_raw_lines: queue.Queue = queue.Queue()
_pending: queue.Queue = queue.Queue()
_ask_lock = threading.Lock()
_idle_handler = None
_started = False


def _reader():
    while True:
        try:
            line = input()
        except EOFError:
            break
        _raw_lines.put(line)


def _dispatcher():
    while True:
        line = _raw_lines.get()
        try:
            waiter = _pending.get_nowait()
        except queue.Empty:
            handler = _idle_handler
            if handler:
                threading.Thread(target=handler, args=(line.strip(),), daemon=True).start()
            continue
        waiter.put(line)


def start(idle_handler=None):
    global _idle_handler, _started
    _idle_handler = idle_handler
    if _started:
        return
    _started = True
    threading.Thread(target=_reader, daemon=True).start()
    threading.Thread(target=_dispatcher, daemon=True).start()


def ask(prompt: str) -> str:
    """Prompt chiqarib, foydalanuvchi yozgan qatorni qaytaradi."""
    if not _started:
        try:
            return input(prompt).strip()
        except EOFError:
            return ""
    with _ask_lock:
        waiter: queue.Queue = queue.Queue()
        _pending.put(waiter)
        print(prompt, end="", flush=True)
        return waiter.get().strip()
