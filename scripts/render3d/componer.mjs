// Une cada render con su sombra (teñida de índigo y fundida en los bordes), recorta y guarda el .webp final.
// Uso: node scripts/render3d/componer.mjs CARPETA_PNG [DESTINO]
import sharp from "sharp";
import { readdirSync } from "node:fs";

const [src, out = "app/assets/tratamientos"] = process.argv.slice(2);
const TINTA = [38, 30, 96];
const FUERZA = 0.62;
const suave = (x) => { const t = Math.min(1, Math.max(0, x)); return t * t * (3 - 2 * t); };

for (const f of readdirSync(src).filter((n) => n.endsWith(".obj.png"))) {
  const nombre = f.replace(".obj.png", "");
  const { data: obj, info } = await sharp(`${src}/${f}`).ensureAlpha().toColourspace("srgb").raw({ depth: "uchar" }).toBuffer({ resolveWithObject: true });
  const { width: w, height: h } = info;
  const som = await sharp(`${src}/${nombre}.sombra.png`).ensureAlpha().extractChannel(3).resize(w, h, { kernel: "cubic" }).blur(w / 500).raw({ depth: "uchar" }).toBuffer();
  const res = Buffer.alloc(w * h * 4);
  let x0 = w, x1 = 0, y0 = h, y1 = 0;
  for (let y = 0; y < h; y++)
    for (let x = 0; x < w; x++) {
      const i = y * w + x, a = obj[i * 4 + 3] / 255;
      const borde = suave((Math.min(x, w - 1 - x) - w * 0.02) / (w * 0.24)) * suave((h * 0.98 - y) / (h * 0.14));
      // se descuenta la penumbra más tenue, que dejaría ver el recuadro de la imagen
      const s = Math.max(0, som[i] / 255 - 0.1) * (nombre === "implante" ? 0.4 : FUERZA) * borde * (1 - a);
      const t = a + s;
      for (let c = 0; c < 3; c++) res[i * 4 + c] = t ? Math.round((obj[i * 4 + c] * a + TINTA[c] * s) / t) : 0;
      res[i * 4 + 3] = Math.round(t * 255);
      if (res[i * 4 + 3] > 0) { x0 = Math.min(x0, x); x1 = Math.max(x1, x); y0 = Math.min(y0, y); y1 = Math.max(y1, y); }
    }
  await sharp(res, { raw: { width: w, height: h, channels: 4 } })
    .extract({ left: x0, top: y0, width: x1 - x0 + 1, height: y1 - y0 + 1 })
    .webp({ quality: 88, alphaQuality: 100, effort: 6 })
    .toFile(`${out}/${nombre}.webp`);
}
