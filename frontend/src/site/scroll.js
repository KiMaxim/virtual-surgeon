// In-page links (#how, #safety, …) scroll to the section's content, not to its padded edge: content that
// fits on screen is centred, taller content starts just below the top. The browser's own anchor jump
// aligns the section's edge (each section has different top padding), and sections above change height
// while the page scrolls (stacking cards, animations that mount near the viewport), so the target is
// measured again when the scroll settles and corrected if it moved.
import { useEffect } from 'react';

const MARGIN = 48;  // breathing room above tall content

// Layout position on the page, ignoring transforms: entrance animations scale and slide cards while
// they come into view, and getBoundingClientRect would measure them mid-animation.
function pageTop(el) {
  let top = 0;
  for (let node = el; node; node = node.offsetParent) top += node.offsetTop;
  return top;
}

function contentBox(section) {
  const kids = [...section.children].filter(k => k.offsetHeight > 0);
  if (!kids.length) return { top: pageTop(section), height: section.offsetHeight };
  const top = Math.min(...kids.map(pageTop));
  const bottom = Math.max(...kids.map(k => pageTop(k) + k.offsetHeight));
  return { top, height: bottom - top };
}

function targetFor(section) {
  const box = contentBox(section);
  const absoluteTop = box.top;
  const room = window.innerHeight;
  const top = box.height <= room - 2 * MARGIN ? absoluteTop - (room - box.height) / 2 : absoluteTop - MARGIN;
  const max = document.documentElement.scrollHeight - room;
  return Math.round(Math.min(max, Math.max(0, top)));
}

function settle(callback) {
  let done = false;
  const finish = () => { if (done) return; done = true; window.removeEventListener('scrollend', finish); callback(); };
  window.addEventListener('scrollend', finish, { once: true });
  setTimeout(finish, 1400);  // browsers without scrollend, or no scroll needed
}

export function scrollToSection(id, { smooth = true } = {}) {
  const section = document.getElementById(id);
  if (!section) return false;
  const behavior = smooth ? 'smooth' : 'instant';
  window.scrollTo({ top: targetFor(section), behavior });
  // One correction, after the layout above has settled.
  settle(() => {
    const again = targetFor(section);
    if (Math.abs(again - window.scrollY) > 2) window.scrollTo({ top: again, behavior });
  });
  return true;
}

export function useAnchorScroll(reduced) {
  useEffect(() => {
    const onClick = event => {
      if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey) return;
      const link = event.target instanceof Element ? event.target.closest('a[href^="#"]') : null;
      const id = link?.getAttribute('href').slice(1);
      if (!id || !document.getElementById(id)) return;
      event.preventDefault();
      history.replaceState(null, '', `#${id}`);
      scrollToSection(id, { smooth: !reduced });
    };
    document.addEventListener('click', onClick);
    // Opened with an address like /#safety: wait for the page to lay out, then place it the same way.
    const id = location.hash.slice(1);
    const timer = id ? setTimeout(() => scrollToSection(id, { smooth: false }), 300) : 0;
    return () => {
      document.removeEventListener('click', onClick);
      clearTimeout(timer);
    };
  }, [reduced]);
}
