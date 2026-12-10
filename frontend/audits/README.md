# Browser acceptance audits

Harnesses that measure the running app in a real browser rather than asserting
on the code that draws it. Each one corresponds to acceptance criteria that
cannot be checked from unit tests: whether ink from two lines of text touches,
where an anchor actually lands, whether a bar overshoots its value mid-animation,
which focus ring a click actually produces.

Start the app first — they drive whatever is at `BASE` (default
`http://localhost:3000`):

```
npm run dev
node audits/a1.mjs         # no two lines of text touch, 320px to 2560px
node audits/product.mjs    # wordmark, rails, motion inside the dashboard
node audits/header.mjs     # the collapse control at each breakpoint
node audits/rail.mjs       # screenshots the left rail open and collapsed
node audits/theme.mjs      # light and dark: contrast against the real ground, and no surface left behind
node audits/shots.mjs      # screenshots to audits/out-*.png (git-ignored)
```

`BASE=https://… node audits/a1.mjs` points them at a deploy instead.

## What each one is careful about

**a1.mjs** counts bands of pixel rows that carry ink, not line boxes. At a
leading below 1 the line boxes overlap by design while the glyphs still clear
each other, so measuring boxes reports failures that are not there. The
background is taken as the modal colour over the region — sampling one pixel
picks up a card border and makes every row look inked.

**theme.mjs** composites each element's background over its ancestors' before
measuring contrast, rather than reading `background-color` off the element
itself. Almost nothing paints its own background — a caption inside a card
inside a section reports `rgba(0, 0, 0, 0)` and would score against white,
which is neither the colour behind it nor a colour on the page. It also holds
"a surface stayed light" to elements big enough to be a ground, because a
status dot and the call to action are supposed to stay light in the dark theme:
the button is the darkest thing on a light page precisely so it can be the
lightest thing on a dark one.

**header.mjs** looks for the mobile navigation as a `[role="dialog"]` in a
portal, not as the inline `#app-navigation`. Below the rail breakpoint the two
are different elements. It reads the chevron's direction off the computed
transform rather than the icon name, because the same icon is used for both
directions and only the rotation distinguishes them.
