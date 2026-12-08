// Guilloche: the engraved line work printed on banknotes to make them hard to copy.
//
// Each "ring" is a closed curve whose radius wobbles with a few sine harmonics.
// Stack dozens of rings whose phases drift a little from one to the next and the
// rings cross each other, producing the moire rosette seen on currency.
//
// All harmonics are whole numbers, so every ring is always a closed curve and the
// pattern can be morphed smoothly by changing amplitudes and phases.

const TAU = Math.PI * 2;
const SVG_NS = "http://www.w3.org/2000/svg";
const round1 = (n) => Math.round(n * 10) / 10;

/** One closed wavy ring as SVG path data. waves = [[harmonic, amplitude, phase], ...] */
function ringPath(radius, waves, points) {
  let d = "";
  for (let p = 0; p <= points; p++) {
    const theta = (p / points) * TAU;
    let scale = 1;
    for (const [k, amplitude, phase] of waves) scale += amplitude * Math.sin(k * theta + phase);
    const r = radius * scale;
    d += (p ? "L" : "M") + round1(r * Math.cos(theta)) + " " + round1(r * Math.sin(theta));
  }
  return d + "Z";
}

/** Path data for every ring of the large rosette. u in 0..1 is how "intricate" it is. */
function rosetteRings(u, spin, radius) {
  const rings = [];

  // Outer rosette: many fine rings in paper colour. Harmonics 8, 16 and 24 give the
  // rigid eight-fold symmetry of engraved currency.
  const outer = 40;
  const drift = 0.075 + 0.06 * u;
  for (let i = 0; i < outer; i++) {
    const f = i / (outer - 1);
    const phase = i * drift;
    rings.push({
      set: "a",
      d: ringPath(
        radius * (0.16 + 0.84 * f),
        [
          [8, 0.045 + 0.04 * u, phase + spin],
          [16, 0.022 + 0.02 * u, -2 * phase - spin],
          [24, 0.008 + 0.009 * u, 3 * phase + 2 * spin],
        ],
        360,
      ),
    });
  }

  // Counter-rosette in gold: twelve-fold, drifting the opposite way.
  const inner = 22;
  for (let i = 0; i < inner; i++) {
    const f = i / (inner - 1);
    const phase = i * (0.12 + 0.05 * u);
    rings.push({
      set: "b",
      d: ringPath(
        radius * 0.66 * (0.14 + 0.86 * f),
        [
          [12, 0.06 + 0.035 * u, -phase + spin],
          [24, 0.025 + 0.02 * u, 2 * phase - spin],
          [36, 0.008 + 0.007 * u, -3 * phase - 2 * spin],
        ],
        300,
      ),
    });
  }
  return rings;
}

/**
 * Build the big rosette inside an <svg> element that has <g id="rosette-a"> and
 * <g id="rosette-b">. Returns { draw(u, spin), paths } where draw() re-computes
 * every ring.
 */
export function createRosette(svg, radius = 440) {
  const groups = { a: svg.querySelector("#rosette-a"), b: svg.querySelector("#rosette-b") };
  const paths = [];
  const first = rosetteRings(0.35, 0, radius);
  first.forEach((ring, i) => {
    const el = document.createElementNS(SVG_NS, "path");
    el.setAttribute("pathLength", "1"); // lets the draw-in animation ignore real length
    el.style.setProperty("--i", String(i));
    groups[ring.set].appendChild(el);
    paths.push(el);
  });

  function draw(u, spin = 0) {
    const rings = rosetteRings(u, spin, radius);
    for (let i = 0; i < rings.length; i++) paths[i].setAttribute("d", rings[i].d);
  }
  draw(0.35, 0);
  return { draw, paths };
}

/**
 * A small unique seal for one transfer, derived from its id and amount, drawn in the
 * colour of its status. Returns SVG markup. Inputs are numbers and a fixed colour
 * string, so the markup is safe to insert with innerHTML.
 */
export function sealMarkup({ id, cents, color, size = 52 }) {
  const c = size / 2;
  const radius = c - 4;
  const k1 = 3 + (id % 4);
  const k2 = 6 + ((id * 3) % 5);
  const k3 = 11 + ((id * 7) % 6);
  const base = (cents % 628) / 100;
  const u = Math.min(1, cents / 100000);
  const rings = 9;

  let body = "";
  for (let i = 0; i < rings; i++) {
    const f = i / (rings - 1);
    const phase = i * (0.2 + 0.1 * u) + base;
    const d = ringPath(
      radius * (0.28 + 0.72 * f),
      [
        [k1, 0.07, phase],
        [k2, 0.04, -phase],
        [k3, 0.015, 0.5 * phase],
      ],
      120,
    );
    body += `<path d="${d}"/>`;
  }
  return (
    `<svg viewBox="${-c} ${-c} ${size} ${size}" width="${size}" height="${size}" ` +
    `fill="none" stroke="${color}" stroke-width="0.7" aria-hidden="true" focusable="false">` +
    `<circle r="${c - 1.5}" stroke-width="1.2"/>${body}</svg>`
  );
}
