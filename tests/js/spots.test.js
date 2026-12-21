// static/spots.js: where a pin's spot is in its picture. The anchor keeps the
// square (`box`); spots of 0.15.0 have none, and their square is worked out as
// then, as the CLI's _spot_point does. Run: node --test tests/js
const test = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const source = fs.readFileSync(path.join(__dirname, "../../src/agent_artifacts/static/spots.js"), "utf8");
const spots = new Function(`${source}\nreturn spots;`)();

test("the square is a quarter of the shorter side, 48 to 400, inside the picture", () => {
  assert.deepEqual(spots.square(800, 1600, 0.5, 0.02), { side: 200, left: 300, top: 0 });
  assert.deepEqual(spots.square(100, 100, 0.5, 0.5), { side: 48, left: 26, top: 26 });
  assert.deepEqual(spots.square(4000, 3000, 1, 1), { side: 400, left: 3600, top: 2600 });
  assert.deepEqual(spots.square(30, 20, 0.5, 0.5), { side: 20, left: 5, top: 0 });
});

test("an anchor's box is its square", () => {
  const was = { w: 800, h: 800 };
  assert.deepEqual(spots.squareOf({ x: 0.5, y: 0.5, box: [350, 250, 200] }, was), { left: 350, top: 250, side: 200 });
  // Without one, or a broken one: as worked out then.
  for (const box of [undefined, [1, 2], [1, 2, 0], [1, 2, 3.5], "350,250,200"]) {
    assert.deepEqual(spots.squareOf({ x: 0.5, y: 0.5, box }, was), { side: 200, left: 300, top: 300 }, String(box));
  }
});

test("the point in its spot, as the CLI's spot_point gives it", () => {
  const pic = "800x1600:0123456789abcdef";
  assert.deepEqual(spots.pointIn({ x: 0.5, y: 0.02, pic }), { x: 0.5, y: 0.16 });
  assert.deepEqual(spots.pointIn({ x: 0.5, y: 0.25, pic, box: [350, 300, 200] }), { x: 0.25, y: 0.5 });
  assert.deepEqual(spots.pointIn({ x: 0.5, y: 0.5 }), { x: 0.5, y: 0.5 });
});
