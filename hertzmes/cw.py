"""CW (Morse code): encoder and streaming decoder.

Morse is a tone switched on and off. A dot lasts one unit, a dash three; the gap between
the parts of a character is one unit, between characters three and between words seven.
At the standard word length a unit is 1.2 / wpm seconds: 60 ms at 20 words per minute.

The decoder works in four steps, all in fixed steps of HOP samples so that the result does
not depend on how the audio is cut into blocks:

1. A running spectrum finds the strongest tone between 300 and 1200 Hz (or watches the
   frequency it was given). Nothing is decoded until a tone stands well clear of the noise,
   which is why noise alone prints nothing. The last two seconds of audio are kept, so the
   characters sent while the tone was being found are not lost.
2. The audio is mixed down on that tone and filtered to a narrow band at 375 samples a
   second. Its strength is averaged over most of a unit, the longest that still lets every
   dot and gap reach its full height, and compared with half the strength of the marks
   nearby, so slow fading is followed. Marks must also stand clear of the noise.
3. The lengths of the marks and gaps give the unit. While they fit the speed in hand it is
   nudged along with them. When one does not fit, the next few are waited for and measured
   again for a range of speeds; the speed that makes the best Morse of them is taken. That
   is how the speed is found at the start and found again when the sender changes it. What
   makes Morse at no speed is not printed.
4. Marks shorter than two units are dots; gaps of two units end a character, five a word.
"""

from __future__ import annotations

import numpy as np

from .dsp import FS

MORSE = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.", "G": "--.", "H": "....",
    "I": "..", "J": ".---", "K": "-.-", "L": ".-..", "M": "--", "N": "-.", "O": "---", "P": ".--.",
    "Q": "--.-", "R": ".-.", "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-", "5": ".....", "6": "-....",
    "7": "--...", "8": "---..", "9": "----.",
    ".": ".-.-.-", ",": "--..--", "?": "..--..", "'": ".----.", "!": "-.-.--", "/": "-..-.",
    "(": "-.--.", ")": "-.--.-", "&": ".-...", ":": "---...", ";": "-.-.-.", "=": "-...-",
    "+": ".-.-.", "-": "-....-", "_": "..--.-", '"': ".-..-.", "$": "...-..-", "@": ".--.-.",
}
# Prosigns are letters run together. Four of them sound exactly like a punctuation mark
# (<AR> +, <BT> =, <KN> (, <AS> &); on the air the prosign is nearly always what is meant,
# so that is how the decoder prints them.
PROSIGNS = {"<AR>": ".-.-.", "<AS>": ".-...", "<BT>": "-...-", "<KA>": "-.-.-", "<KN>": "-.--.",
            "<SK>": "...-.-", "<SN>": "...-.", "<HH>": "........", "<SOS>": "...---..."}
UNKNOWN = "*"                 # printed for a pattern that is not a character
_TEXT = {**{code: ch for ch, code in MORSE.items()}, **{code: name for name, code in PROSIGNS.items()}}


# ---- encoder ---------------------------------------------------------------------------
def _patterns(text: str) -> list[list[str]]:
    """The message as words, each a list of dot-dash patterns. <XY> is sent as one character."""
    words = []
    for word in text.upper().split():
        codes, i = [], 0
        while i < len(word):
            j = word.find(">", i) if word[i] == "<" else -1
            if j > 0:
                name = word[i:j + 1]
                codes.append(PROSIGNS.get(name) or "".join(MORSE.get(c, "") for c in name[1:-1]))
                i = j + 1
            else:
                codes.append(MORSE.get(word[i], ""))     # what Morse has no pattern for is left out
                i += 1
        codes = [c for c in codes if c]
        if codes:
            words.append(codes)
    return words


def timing(text: str, wpm: float = 20.0) -> list[tuple[bool, float]]:
    """The message as (key down?, seconds) pieces, from the first mark to the last."""
    unit = 1.2 / wpm
    out: list[tuple[bool, float]] = []
    for w, word in enumerate(_patterns(text)):
        if w:
            out.append((False, 7 * unit))
        for c, code in enumerate(word):
            if c:
                out.append((False, 3 * unit))
            for e, element in enumerate(code):
                if e:
                    out.append((False, unit))
                out.append((True, unit if element == "." else 3 * unit))
    return out


_EDGE = int(0.005 * FS)       # keying edges take about 5 ms, so there are no key clicks


def render(keying: list[tuple[bool, float]], tone_hz: float = 700.0, amplitude: float = 0.5) -> np.ndarray:
    """Audio at 12 kHz for (key down?, seconds) pieces, with shaped edges."""
    if not keying:
        return np.zeros(0, np.float32)
    edges = np.round(np.cumsum([0.0] + [s for _, s in keying]) * FS).astype(int)
    key = np.zeros(edges[-1] + 2 * _EDGE)
    for (down, _), a, b in zip(keying, edges[:-1], edges[1:]):
        if down:
            key[_EDGE + a:_EDGE + b] = 1.0
    shape = np.hanning(_EDGE + 2)[1:-1]
    key = np.convolve(key, shape / shape.sum(), mode="same")
    tone = np.sin(2 * np.pi * tone_hz * np.arange(len(key)) / FS)
    return (amplitude * key * tone).astype(np.float32)


def encode(text: str, wpm: float = 20.0, tone_hz: float = 700.0, amplitude: float = 0.5) -> np.ndarray:
    """Audio at 12 kHz for a message. Prosigns are written <AR>, <SK>, <BT> and so on."""
    return render(timing(text, wpm), tone_hz, amplitude)


# ---- decoder ---------------------------------------------------------------------------
HOP = 512                                        # the decoder's step: 43 ms of audio
_BIN = FS / (2 * HOP)                            # the spectrum's resolution, 11.7 Hz
_WINDOW = np.hanning(2 * HOP)
_WINDOW_POWER = float(np.sum(_WINDOW ** 2))
_FRAMES = 24                                     # spectra averaged: one second
_BACKLOG = 47 * HOP                              # audio kept while looking for a tone: 2 s
_HOLD_S = 3.0                                    # a tone is given up after this long without a mark
_DEC = 32
RATE = FS / _DEC                                 # the narrow-band signal's rate, 375 a second
_TAPS = np.hanning(6 * _DEC + 2)[1:-1]
_TAPS /= _TAPS.sum()                             # 16 ms: about 100 Hz wide
_RHO = [float(np.dot(_TAPS[:len(_TAPS) - _DEC * k], _TAPS[_DEC * k:])) for k in range(6)]
_COHERENT = 17                                   # averaged with its phase for at most this long (45 ms),
#                                                  so a tone 5 Hz off loses little; beyond that, strength only
_SPEEDS = [1.2 / 40 * RATE * 2 ** (k / 2) for k in range(6)]     # units tried for an unknown speed
_SMOOTH = 0.7                                    # of a unit: the signal's strength is averaged this long
_SQUELCH = 3.2                                   # marks must be this many times stronger than the noise
_GRID = np.exp(np.linspace(np.log(1.2 / 50 * RATE), np.log(1.2 / 6 * RATE), 80))    # 50 to 6 wpm
_LOG_GRID = np.log(_GRID)
_TYPICAL = float(np.log(1.2 / 20 * RATE))
_AHEAD = 10                                      # marks and gaps waited for when one does not fit
_LN3, _LN7, _CAP, _STEP = np.log(3.0), np.log(7.0), np.log(1.6), np.log(1.25)
_GOOD, _FAIR, _BAD = 0.16, 0.25, 0.30            # misfit: is Morse; will do for want of better; is not Morse
_GIVE_UP_S = 6.0


def _noise_gain(n: int) -> float:
    """What white noise of unit strength comes to after the filter and an average of n."""
    total = n * _RHO[0] + 2 * sum((n - k) * _RHO[k] for k in range(1, min(n, len(_RHO))))
    return float(np.sqrt(total)) / n


def _sliding_max(x: np.ndarray, back: int, ahead: int) -> np.ndarray:
    """max of x (which is not negative) over [i - back, i + ahead] for every i."""
    k = back + ahead + 1
    padded = np.zeros(-(-(len(x) + k - 1) // k) * k)
    padded[back:back + len(x)] = x
    blocks = padded.reshape(-1, k)
    before = np.maximum.accumulate(blocks, axis=1).ravel()
    after = np.maximum.accumulate(blocks[:, ::-1], axis=1)[:, ::-1].ravel()
    return np.maximum(after[:len(x)], before[k - 1:k - 1 + len(x)])


def _peak_hz(spectrum: np.ndarray, k: int) -> float:
    """Frequency of the peak at bin k, placed between the bins by its neighbours."""
    a, b, c = np.log(spectrum[k - 1:k + 2] + 1e-300)
    bend = a - 2 * b + c
    return (k + (float(np.clip(0.5 * (a - c) / bend, -0.5, 0.5)) if bend < 0 else 0.0)) * _BIN


def _span(u: float) -> int:
    """Samples the signal's strength is averaged over for a unit of u: most of a unit, to
    keep the noise down, yet short enough for every dot and gap to reach its full height
    even from a hurried fist. Always odd."""
    return max(3, int(round(_SMOOTH * u))) | 1


def _fits(mark: bool, r: float) -> bool:
    """Is a mark or gap of r units what the speed in hand would send?"""
    if mark:
        return 0.7 <= r <= 1.4 or 2.2 <= r <= 4.2
    return r >= 0.55


def _misfits(marks, gaps) -> np.ndarray:
    """For every unit of the grid: how far these marks are from 1 or 3 units and these gaps
    from 1, 3, or 7 and more, on average (0.1 is a tenth too long or too short)."""
    m = np.log(np.asarray(marks, dtype=float))[:, None] - _LOG_GRID
    g = np.log(np.asarray(gaps, dtype=float))[:, None] - _LOG_GRID
    cost = np.minimum(np.minimum(np.abs(m), np.abs(m - _LN3)), _CAP).sum(axis=0)
    near = np.minimum(np.minimum(np.abs(g), np.abs(g - _LN3)), np.abs(g - _LN7))
    cost += 0.5 * np.where(g > _LN7, 0.0, np.minimum(near, _CAP)).sum(axis=0)
    return cost / max(len(m) + 0.5 * len(g), 0.5)


def _best_unit(marks, gaps, unit: float | None) -> tuple[float, float]:
    """The unit that explains these marks and gaps best, and its misfit. All dots, or all
    dashes, fit two speeds equally well: then the one nearer the speed in hand wins, or
    with none the one nearer 20 wpm."""
    miss = _misfits(marks, gaps)
    k = int(np.argmin(miss + 0.01 * np.abs(_LOG_GRID - (np.log(unit) if unit else _TYPICAL))))
    return float(_GRID[k]), float(miss[k])


class Decoder:
    """Streaming Morse receiver. feed() 12 kHz audio in blocks of any size; it returns the
    text decoded since the last call. Prosigns come out as <AR>, <SK>, <BT> and so on, a
    pattern that is no character as "*". A character is printed about seven units after
    its last mark, and a few characters later than that while the speed is being found.
    flush() prints what is still being worked out when the audio ends.

    tone_hz pins the decoder to one tone (it follows it within 25 Hz); without it the
    strongest steady tone between 300 and 1200 Hz is taken, and another is looked for when
    that one has been silent for a few seconds."""

    def __init__(self, tone_hz: float | None = None):
        self._pin = float(tone_hz) if tone_hz else None
        low, high = int(np.ceil(300 / _BIN)), int(1200 / _BIN) + 1
        if self._pin:
            k = int(round(self._pin / _BIN))
            self._lo, self._hi = max(2, k - 2), min(HOP - 2, k + 3)
        else:
            self._lo, self._hi = low, high
        self._nlo, self._nhi = min(self._lo, low), max(self._hi, high)    # where the noise is measured
        self.reset()

    def reset(self) -> None:
        self._raw = np.zeros(HOP, np.float32)     # audio still needed; one silent step comes first
        self._raw0 = -HOP                         # sample number of _raw[0]
        self._waiting: list[np.ndarray] = []      # blocks that do not make up a step yet
        self._nwaiting = 0
        self._done = 0                            # samples dealt with
        self._spectra = np.zeros((_FRAMES, HOP + 1))
        self._nspectra = 0
        self._locked = False
        self._tone = 0.0
        self._sigma = 0.0                         # noise strength, as one audio sample's
        self._lost_at = 0                         # where the last tone was given up
        self._printed = self._spaced = False
        self._clear()

    def _clear(self) -> None:
        """Forget one tone's signal, ready for the next."""
        self._bb = np.zeros(0, np.complex128)     # the narrow-band signal still needed
        self._bb0 = 0                             # number of _bb[0], counted from the lock
        self._phase = 0.0
        self._mixed = np.zeros(len(_TAPS) - _DEC, np.complex128)
        self._scan = 0                            # everything before this has been looked at
        self._pos = 0.0                           # where the mark or gap now running began
        self._mark = False
        self._first = True
        self._gap = 0.0                           # how long the gap now running has lasted at least
        self._level = 0.0                         # strongest signal lately, fading away in seconds
        self._level_at = 0
        self._runs: list[tuple[bool, float, float]] = []    # (mark?, length, start) not yet read
        self._unit: float | None = None           # length of a dot in narrow-band samples, once known
        self._tried = 0                           # where the speed was last looked for
        self._calm = 0                            # marks and gaps to read before doubting the speed again
        self._sym: list[str] = []                 # the character being received, as dots and dashes
        self._sym_at = 0.0                        # where its first mark began

    # -- what it has locked to -----------------------------------------------------------
    @property
    def locked(self) -> bool:
        return self._locked

    @property
    def tone_hz(self) -> float:
        """The tone being received (the pinned one while waiting for it), or 0.0 for none."""
        return float(self._tone) if self._locked else (self._pin or 0.0)

    @property
    def wpm(self) -> float:
        """The sender's speed, or 0.0 while it is not known."""
        return float(1.2 * RATE / self._unit) if self._locked and self._unit else 0.0

    # -- audio in ---------------------------------------------------------------------------
    def feed(self, audio: np.ndarray) -> str:
        block = np.array(audio, dtype=np.float32).ravel()      # a copy: the caller may use its buffer again
        self._waiting.append(block)
        self._nwaiting += len(block)
        if self._raw0 + len(self._raw) + self._nwaiting - self._done < HOP:
            return ""
        self._raw = np.concatenate([self._raw] + self._waiting)
        self._waiting, self._nwaiting = [], 0
        out: list[str] = []
        while self._raw0 + len(self._raw) - self._done >= HOP:
            self._hop(out)
        drop = self._done - _BACKLOG - HOP - self._raw0
        if drop > 0:
            self._raw = self._raw[drop:]
            self._raw0 += drop
        return "".join(out)

    def flush(self) -> str:
        """The audio has ended: print what was still being worked out, and start afresh."""
        waiting = self._raw0 + len(self._raw) + self._nwaiting - self._done
        out = [self.feed(np.zeros(3 * HOP - waiting, np.float32))]
        if self._locked:
            self._finish(out, space=False)
        self.reset()
        return "".join(out)

    def _hop(self, out: list[str]) -> None:
        a = self._done - self._raw0
        self._done += HOP
        frame = self._raw[a - HOP:a + HOP]
        self._spectra[self._nspectra % _FRAMES] = np.abs(np.fft.rfft(frame * _WINDOW)) ** 2
        self._nspectra += 1
        if self._nspectra < 6:
            return
        spectrum = self._spectra[:min(self._nspectra, _FRAMES)].mean(axis=0)
        noise = float(np.median(spectrum[self._nlo:self._nhi]))
        self._sigma = float(np.sqrt(noise / _WINDOW_POWER))
        if not self._locked:
            k = self._lo + int(np.argmax(spectrum[self._lo:self._hi]))
            if not spectrum[k] > 6.0 * noise:
                return
            self._locked, self._tone = True, self._steer(_peak_hz(spectrum, k))
            self._clear()
            start = max(self._done - _BACKLOG, self._lost_at, 0)
            self._mix(self._raw[start - self._raw0:a + HOP])
        else:
            k0 = int(round(self._tone / _BIN))
            k = k0 - 2 + int(np.argmax(spectrum[k0 - 2:k0 + 3]))
            if spectrum[k] > 2.5 * noise:
                self._tone = self._steer(self._tone + 0.1 * (_peak_hz(spectrum, k) - self._tone))
            elif not self._mark and self._bb0 + len(self._bb) - self._pos > _HOLD_S * RATE:
                self._finish(out, space=True)          # the tone has gone
                self._locked, self._lost_at = False, self._done
                return
            self._mix(frame[HOP:])
        self._detect(out)

    def _steer(self, hz: float) -> float:
        if self._pin:
            return min(max(hz, self._pin - 25.0), self._pin + 25.0)
        return min(max(hz, 3 * _BIN), FS / 2 - 3 * _BIN)

    def _mix(self, x: np.ndarray) -> None:
        """Bring the tone down to 0 Hz and keep a narrow band around it, at 375 samples a second."""
        phase = self._phase + 2 * np.pi * self._tone / FS * np.arange(1, len(x) + 1)
        self._phase = float(phase[-1] % (2 * np.pi))
        z = np.concatenate([self._mixed, x * np.exp(-1j * phase)])
        self._mixed = z[len(z) - (len(_TAPS) - _DEC):]
        y = np.lib.stride_tricks.sliding_window_view(z, len(_TAPS))[::_DEC] @ _TAPS
        self._bb = np.concatenate([self._bb, y])

    # -- marks and gaps ---------------------------------------------------------------------------
    def _detect(self, out: list[str], final: bool = False) -> None:
        for _ in range(4):
            if self._unit is None and not self._acquire(final):
                break
            self._measure(final)
            if not self._read(out, final):         # True: the speed is not what the measuring assumed
                break
        keep = min(self._scan, int(self._runs[0][2]) if self._runs else self._scan) - 340 - self._bb0
        if keep > 0:
            self._bb = self._bb[keep:]
            self._bb0 += keep

    def _edges(self, u: float, i0: int, mark: bool, end: int) -> tuple[list[tuple[float, int]], float]:
        """Where the tone comes on and goes off between the kept samples i0 and end, measured
        for a unit of u and starting from `mark`: the (time, sample) of every change, and the
        strongest signal met."""
        span = _span(u)
        first = min(span, _COHERENT)
        rest = span - first + 1
        env = np.abs(np.convolve(self._bb, np.full(first, 1.0 / first), mode="same"))
        if rest > 1:
            env = np.convolve(env, np.full(rest, 1.0 / rest), mode="same")
        # noise alone reaches 3.2 times its own strength about once in 30 000 tries; averaging
        # strengths (the slow speeds) narrows that
        narrowed = 0.886 + (_SQUELCH - 0.886) / np.sqrt(1 + (rest - 1) / first)
        floor = self._sigma * _noise_gain(first) * narrowed
        # on is more than half the strength of the marks within four units: of those before or of
        # those after, whichever are the weaker, so that fading does not hide the weaker ones
        reach = int(round(4 * u))
        near = np.minimum(_sliding_max(env, reach, span), _sliding_max(env, span, reach))
        level = np.maximum(0.5 * near[i0:end], max(0.1 * self._level, floor))
        d = env[i0:end] - level
        on = d > 0
        on[0] = mark
        shortest = max(2.0, 0.25 * u)                   # anything shorter is a flicker, not keying
        changes: list[tuple[float, int]] = []
        for i in np.flatnonzero(on[1:] != on[:-1]) + 1:
            step = d[i - 1] - d[i]
            t = self._bb0 + i0 + i - 1 + (min(max(d[i - 1] / step, 0.0), 1.0) if step else 0.5)
            if changes and t - changes[-1][0] < shortest:
                changes.pop()                           # off and on again at once: neither happened
            else:
                changes.append((float(t), int(i)))
        return changes, float(env[i0:end].max())

    def _measure(self, final: bool) -> None:
        """Find the marks and gaps in what has not been looked at yet."""
        u, base = self._unit, self._bb0
        span = _span(u)
        end = len(self._bb) if final else len(self._bb) - (span // 2 + int(round(4 * u)))
        i0 = self._scan - base
        if end - i0 < 2 or len(self._bb) <= span:
            return
        changes, top = self._edges(u, i0, self._mark, end)
        self._level *= 0.5 ** (max(0, base + end - self._level_at) / RATE)
        self._level, self._level_at = max(self._level, top), base + end
        limit = np.inf if final else base + end - 1 - max(2.0, 0.25 * u)
        while changes and changes[0][0] <= limit:
            self._change(changes.pop(0)[0])
        if final and self._mark:
            self._change(float(base + end))
        # what could not be settled yet is looked at again next time
        self._scan = base + i0 + changes[0][1] - 1 if changes else base + end - 1
        settled = min(changes[0][0], limit) if changes else limit
        self._gap = 0.0 if self._mark else max(0.0, min(settled, base + end) - self._pos)

    def _change(self, t: float) -> None:
        if not (self._first and not self._mark):        # the silence before the first mark says nothing
            self._runs.append((self._mark, t - self._pos, self._pos))
        self._first = False
        self._pos, self._mark = t, not self._mark

    # -- speed -----------------------------------------------------------------------------------------
    def _survey(self, start: float, mark: bool, final: bool, pressed: bool) -> tuple[float, float] | None:
        """Measure what follows `start` afresh for each of a range of speeds, and return the
        (unit, misfit) of the one that makes the best Morse of it, or None if none makes
        Morse of it yet. Measured for too fast a speed, noise breaks the marks up; for too
        slow a speed the dots run together: either way the lengths stop being 1s and 3s."""
        i0 = max(int(np.ceil(start)) - self._bb0, 0)
        best = None
        for trial in _SPEEDS:
            span = _span(trial)
            end = len(self._bb) - (0 if final else span // 2)
            if end - i0 < 2 or len(self._bb) <= span:
                continue
            changes, _ = self._edges(trial, i0, mark, end)
            lengths = np.maximum(np.diff([start] + [t for t, _ in changes]), 0.5)
            marks, gaps = (lengths[0::2], lengths[1::2]) if mark else (lengths[1::2], lengths[2::2])
            if not len(marks):
                continue
            u, miss = _best_unit(marks, gaps, self._unit)
            if not 0.8 <= u / trial <= 1.25:            # not the speed this was measured for
                continue
            down = mark ^ (len(changes) % 2 == 1)
            over = not down and self._bb0 + end - changes[-1][0] >= 8 * u
            passed = miss <= _GOOD and (final or over or len(marks) + len(gaps) >= 9)
            if (passed or (pressed and miss <= _FAIR)) and (best is None or miss < best[1]):
                best = (u, miss)
        return best

    def _acquire(self, final: bool) -> bool:
        """Find the speed of what follows the scan point. True once it is known."""
        n = self._bb0 + len(self._bb)
        if not final and n - self._tried < 64:
            return False
        self._tried = n
        late = n - self._scan > _GIVE_UP_S * RATE
        found = self._survey(self._pos, self._mark, final, final or late)
        if found:
            self._unit = found[0]
            return True
        if late:                                        # no speed makes Morse of it: let the older half go
            self._scan += int(_GIVE_UP_S / 2 * RATE)
            self._pos, self._mark, self._sym = float(self._scan), False, []
        return False

    def _again(self, start: float, mark: bool) -> None:
        """Go back to where a mark or gap began, to measure from there once more."""
        self._pos, self._mark = start, mark
        self._scan = max(int(np.ceil(start)), self._bb0)
        self._runs, self._sym = [], []
        self._tried = 0

    # -- text ------------------------------------------------------------------------------------------
    def _read(self, out: list[str], final: bool) -> bool:
        """Turn measured marks and gaps into text. True if they have to be measured again
        because the speed turned out to be different."""
        while self._runs:
            mark, length, start = self._runs[0]
            u = self._unit
            r = length / u
            if _fits(mark, r):
                if mark or r < 1.4:                     # follow the sender: dots, dashes and short gaps
                    u *= float(np.exp(0.1 * np.log(r / 3 if r >= 2 else r)))
                    u = self._unit = float(min(max(u, _GRID[0]), _GRID[-1]))
            else:
                if not (final or len(self._runs) > _AHEAD or self._gap >= 16 * u):
                    return False                        # wait and see what follows
                if self._calm <= 0:
                    self._calm = 6
                    window = self._runs[:_AHEAD + 1]
                    miss = _misfits([n for m, n, _ in window if m], [n for m, n, _ in window if not m])
                    now = float(miss[int(np.argmin(np.abs(_LOG_GRID - np.log(u))))])
                    # the character under way was begun at the old speed's reckoning: take it again
                    origin = (self._sym_at, True) if self._sym else (start, mark)
                    found = self._survey(*origin, final, False)
                    if found and abs(np.log(found[0] / u)) > _STEP and found[1] < now - 0.05:
                        self._unit = found[0]           # the sender has changed speed
                        self._again(*origin)
                        return True
                    if now > _BAD and len(window) > _AHEAD:
                        self._unit = None               # this is not Morse at any speed: print nothing
                        self._again(*origin)
                        return True
            self._runs.pop(0)
            self._calm -= 1
            if mark:
                if not self._sym:
                    self._sym_at = start
                self._sym.append("." if length < 2 * u else "-")
            else:
                self._gap_seen(length, u, out)
        if not self._mark and self._unit:
            self._gap_seen(self._gap, self._unit, out)
        return False

    def _gap_seen(self, length: float, u: float, out: list[str]) -> None:
        if length >= 2 * u and self._sym:
            out.append(_TEXT.get("".join(self._sym), UNKNOWN))
            self._sym = []
            self._printed, self._spaced = True, False
        if length >= 5 * u and self._printed and not self._spaced and not self._sym:
            out.append(" ")
            self._spaced = True

    def _finish(self, out: list[str], space: bool) -> None:
        """Read whatever is left of this tone's signal."""
        self._detect(out, final=True)
        if self._unit and self._mark:                   # still key down: that is where it ends
            self._change(float(self._bb0 + len(self._bb)))
            self._read(out, True)
        if self._unit:
            self._gap_seen((7 if space else 3) * self._unit, self._unit, out)
