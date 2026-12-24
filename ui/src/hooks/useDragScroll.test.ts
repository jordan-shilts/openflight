import { createElement } from 'react';
import { renderToStaticMarkup } from 'react-dom/server';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { attachDragScroll, createDragScrollRef, useDragScroll } from './useDragScroll';

// These tests run without a DOM: Node's EventTarget stands in for the window and the list.
class FakeList extends EventTarget {
  scrollHeight = 2000;
  clientHeight = 400;
  clientWidth = 300;
  clientLeft = 0;
  top = 500;
  get scrollTop() {
    return this.top;
  }
  set scrollTop(value: number) {
    this.top = Math.round(value);
  }
  getBoundingClientRect() {
    return { left: 0 };
  }
}

let win: EventTarget;
let list: FakeList;
let reducedMotion: boolean;
let frames: Map<number, FrameRequestCallback>;
let nextFrame: number;

function pointer(type: string, y: number, time: number, extra: Record<string, unknown> = {}): Event {
  const event = new Event(type, { cancelable: true });
  const fields = { pointerId: 1, pointerType: 'mouse', button: 0, buttons: 1, clientX: 50, clientY: y, ...extra };
  for (const [key, value] of Object.entries({ ...fields, timeStamp: time })) {
    Object.defineProperty(event, key, { value });
  }
  return event;
}

const down = (y: number, time = 0, extra = {}) => list.dispatchEvent(pointer('pointerdown', y, time, extra));
const move = (y: number, time: number, extra = {}) => win.dispatchEvent(pointer('pointermove', y, time, extra));
const up = (y: number, time: number, extra = {}) =>
  win.dispatchEvent(pointer('pointerup', y, time, { buttons: 0, ...extra }));
/** True when the click got through. */
const click = () => win.dispatchEvent(new Event('click', { cancelable: true }));

function runFrame(time: number): void {
  const due = [...frames.values()];
  frames.clear();
  due.forEach((callback) => callback(time));
}

const asElement = (fake: FakeList) => fake as unknown as HTMLElement;

beforeEach(() => {
  vi.useFakeTimers();
  reducedMotion = false;
  frames = new Map();
  nextFrame = 1;
  list = new FakeList();
  win = Object.assign(new EventTarget(), {
    setTimeout: (callback: () => void, ms: number) => setTimeout(callback, ms),
    clearTimeout: (id: number) => clearTimeout(id),
    matchMedia: () => ({ matches: reducedMotion }),
  });
  vi.stubGlobal('window', win);
  vi.stubGlobal('requestAnimationFrame', (callback: FrameRequestCallback) => {
    frames.set(nextFrame, callback);
    return nextFrame++;
  });
  vi.stubGlobal('cancelAnimationFrame', (id: number) => frames.delete(id));
});

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe('dragging', () => {
  beforeEach(() => {
    attachDragScroll(asElement(list));
  });

  it('scrolls with the pointer once past the threshold, without a jump', () => {
    down(200);
    move(193, 10);
    expect(list.scrollTop).toBe(500);
    move(190, 20);
    expect(list.scrollTop).toBe(502);
    move(150, 30);
    expect(list.scrollTop).toBe(542);
    move(170, 40);
    expect(list.scrollTop).toBe(522);
  });

  it('stops at the ends and turns round at once', () => {
    list.top = 10;
    down(100);
    move(300, 10);
    expect(list.scrollTop).toBe(0);
    move(290, 20);
    expect(list.scrollTop).toBe(10);
    move(-3000, 30);
    expect(list.scrollTop).toBe(1600);
  });

  it.each([
    ['touch', { pointerType: 'touch' }],
    ['pen', { pointerType: 'pen' }],
    ['the right button', { button: 2, buttons: 2 }],
    ['the scrollbar', { clientX: 305 }],
    ['a text field', { target: { closest: () => ({}) } }],
  ])('leaves %s alone', (_name, extra) => {
    down(200, 0, extra);
    move(100, 10, extra);
    up(100, 20, extra);
    expect(list.scrollTop).toBe(500);
    expect(click()).toBe(true);
  });

  it('ignores a sideways drag, even if it turns vertical later', () => {
    down(200);
    move(195, 10, { clientX: 90 });
    move(100, 20, { clientX: 90 });
    expect(list.scrollTop).toBe(500);
  });

  it('ignores other pointers', () => {
    down(200);
    move(100, 10, { pointerId: 2 });
    up(100, 20, { pointerId: 2 });
    expect(list.scrollTop).toBe(500);
    move(180, 30);
    expect(list.scrollTop).toBe(512);
  });

  it('blocks text selection and picture dragging only while pressed', () => {
    const allowed = (type: string) => win.dispatchEvent(new Event(type, { cancelable: true }));
    expect(allowed('selectstart')).toBe(true);
    down(200);
    expect(allowed('selectstart')).toBe(false);
    expect(allowed('dragstart')).toBe(false);
    up(200, 10);
    expect(allowed('selectstart')).toBe(true);
    expect(allowed('dragstart')).toBe(true);
  });

  it('ends when the button came up out of sight', () => {
    down(200);
    move(150, 10);
    const top = list.scrollTop;
    move(100, 500, { buttons: 0 });
    move(50, 510);
    expect(list.scrollTop).toBe(top);
    expect(frames.size).toBe(0);
  });

  it('ends on pointercancel, with no momentum and no swallowed click', () => {
    down(200);
    move(150, 10);
    win.dispatchEvent(pointer('pointercancel', 150, 20));
    const top = list.scrollTop;
    move(100, 30);
    expect(list.scrollTop).toBe(top);
    expect(frames.size).toBe(0);
    expect(click()).toBe(true);
  });
});

describe('clicks', () => {
  beforeEach(() => {
    attachDragScroll(asElement(list));
  });

  it('lets a tap through, even a slightly shaky one', () => {
    down(200);
    move(205, 10);
    up(205, 20);
    expect(click()).toBe(true);
  });

  it('swallows the click of a drag, and only that one', () => {
    const opened = vi.fn();
    down(200);
    move(150, 10);
    up(150, 20);
    win.addEventListener('click', opened);
    expect(click()).toBe(false);
    expect(opened).not.toHaveBeenCalled();
    expect(click()).toBe(true);
    expect(opened).toHaveBeenCalledTimes(1);
  });

  it('lets a later click through when the drag made none', () => {
    down(200);
    move(150, 10);
    up(-50, 20);
    vi.runAllTimers();
    expect(click()).toBe(true);
  });

  it('lets a tap through on a list too short to scroll', () => {
    list.scrollHeight = list.clientHeight;
    down(200);
    move(180, 10);
    up(180, 20);
    expect(click()).toBe(true);
  });
});

describe('momentum', () => {
  let detach: () => void;
  beforeEach(() => {
    detach = attachDragScroll(asElement(list));
  });

  const flick = () => {
    down(300);
    move(280, 10);
    move(260, 20);
    move(240, 30);
    up(240, 32);
  };

  it('coasts on in the same direction, slows down and stops', () => {
    flick();
    const released = list.scrollTop;
    const steps: number[] = [];
    let time = 40;
    for (; frames.size > 0 && time < 5000; time += 16) {
      const before = list.scrollTop;
      runFrame(time);
      steps.push(list.scrollTop - before);
    }
    expect(frames.size).toBe(0);
    expect(time).toBeLessThan(1500);
    expect(list.scrollTop).toBeGreaterThan(released + 50);
    expect(steps[1]).toBeGreaterThan(steps[10]);
  });

  it('does not coast when the finger stopped before letting go', () => {
    down(300);
    move(240, 20);
    up(240, 400);
    expect(frames.size).toBe(0);
  });

  it('does not coast with reduced motion', () => {
    reducedMotion = true;
    flick();
    expect(list.scrollTop).toBe(552);
    expect(frames.size).toBe(0);
  });

  it('stops at the end of the list', () => {
    list.top = 1540;
    flick();
    runFrame(40);
    runFrame(56);
    expect(list.scrollTop).toBe(1600);
    expect(frames.size).toBe(0);
  });

  it.each(['pointerdown', 'wheel'])('stops on %s', (type) => {
    flick();
    expect(frames.size).toBe(1);
    list.dispatchEvent(pointer(type, 200, 40, { pointerType: 'touch' }));
    expect(frames.size).toBe(0);
  });

  it('gives way when something else scrolls the list', () => {
    flick();
    runFrame(40);
    list.top = 0;
    runFrame(56);
    expect(list.scrollTop).toBe(0);
    expect(frames.size).toBe(0);
  });

  it('stops everything on cleanup', () => {
    flick();
    detach();
    expect(frames.size).toBe(0);
    expect(click()).toBe(true);
    const top = list.scrollTop;
    down(200, 50);
    move(100, 60);
    expect(list.scrollTop).toBe(top);
  });

  it('drops a drag in progress on cleanup', () => {
    down(200);
    move(150, 10);
    detach();
    const top = list.scrollTop;
    move(100, 20);
    expect(list.scrollTop).toBe(top);
    expect(win.dispatchEvent(new Event('selectstart', { cancelable: true }))).toBe(true);
  });
});

describe('the ref', () => {
  const drag = (target: FakeList) => {
    target.dispatchEvent(pointer('pointerdown', 200, 0));
    move(150, 10);
    up(150, 500);
  };

  it('follows an element that mounts late, is swapped and unmounts', () => {
    const ref = createDragScrollRef<HTMLElement>();
    expect(ref.current).toBeNull();

    ref.current = asElement(list);
    expect(ref.current).toBe(list);
    drag(list);
    expect(list.scrollTop).toBe(542);

    const second = new FakeList();
    ref.current = asElement(second);
    drag(list);
    drag(second);
    expect(list.scrollTop).toBe(542);
    expect(second.scrollTop).toBe(542);

    ref.current = null;
    drag(second);
    expect(second.scrollTop).toBe(542);
  });

  it('comes from the hook empty and ready for React to set', () => {
    let ref: ReturnType<typeof useDragScroll<HTMLDivElement>> | undefined;
    function List() {
      const own = useDragScroll<HTMLDivElement>();
      return createElement('div', { ref: own }, String((ref = own) !== undefined));
    }
    expect(renderToStaticMarkup(createElement(List))).toBe('<div>true</div>');
    expect(ref).toHaveProperty('current', null);
  });
});
