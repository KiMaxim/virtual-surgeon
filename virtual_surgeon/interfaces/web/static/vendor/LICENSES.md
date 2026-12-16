# Third-party code in this folder

Vendored once from jsDelivr's single-file ES module builds (`https://cdn.jsdelivr.net/npm/<pkg>@<version>/+esm`), with the
internal `/npm/...` import paths rewritten to bare names that the page's import map resolves, and source-map links removed.
Nothing is fetched from the internet at runtime.

| File | Package | Version | License |
|---|---|---|---|
| `react.mjs` | react | 19.3.1 | MIT, Copyright (c) Meta Platforms, Inc. and affiliates |
| `react-dom.mjs`, `react-dom-client.mjs` | react-dom | 19.3.1 | MIT, Copyright (c) Meta Platforms, Inc. and affiliates |
| `scheduler.mjs` | scheduler | 0.28.0 | MIT, Copyright (c) Meta Platforms, Inc. and affiliates |
| `ogl.mjs` | ogl | 1.0.11 | Unlicense (public domain) |
| `../dither-veil.js` | React Bits, DitherVeil (ported) | main, 2026-12-14 | MIT + Commons Clause, below |
| `../strands.js` | React Bits, Strands (ported) | main, 2026-12-14 | MIT + Commons Clause, below |
| `../scroll-expand.js` | React Bits, ScrollExpand (ported; adds a `media` prop) | main, 2026-12-14 | MIT + Commons Clause, below |
| `../agent.png` | A still frame of Strands rendered by this app | 2026-12-14 | as above |

## React Bits license (applies to `../dither-veil.js`, `../strands.js`, `../scroll-expand.js`)

MIT + Commons Clause License Condition v1.0

Copyright (c) 2026 David Haz

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, and distribute the Software **as part of an application, website, or product**, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

## Commons Clause Restriction

You may use this Software, including for any commercial purpose, **so long as you do not sell, sublicense, or redistribute the components themselves-whether alone, in a bundle, or as a ported version.**

The same restriction covers the React Bits tools (Background Studio, Texture Lab, Shape Magic, Center Stage, Sound Lab and any tools added later) and the sounds in the sound library. **You may not sell, sublicense, or redistribute the tools or the sounds themselves, or offer the tools or a substantially similar copy of them as a hosted service-whether alone, in a bundle, or as a ported version.**

What you make with the tools is yours to use. You can use exported code, images, videos, and audio files in any personal or commercial application, website, or product, including paid ones. **You may not sell or redistribute the exports on their own, either individually or as the product itself, such as a sound, texture, background, or template pack.**

## No Warranty

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
