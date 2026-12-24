# Ilustraciones 3D de tratamientos

Las diez imágenes de `app/assets/tratamientos/` se modelan y renderizan por código con [Blender](https://www.blender.org/download/lts/) 4.5 LTS (Cycles). Son ilustraciones de referencia, no modelos anatómicos. El sitio no necesita Blender: solo usa los `.webp`.

```bash
mkdir -p /tmp/r3d
# escenas: brackets, general, alineador, implante, ortopedia, laser, blanqueamiento, atm, trigemino, quirurgica
blender -b --factory-startup -P scripts/render3d/escenas.py -- /tmp/r3d brackets,implante 1400 160
node scripts/render3d/componer.mjs /tmp/r3d
```

- `escenas.py`: dientes, encía, aparatología, materiales y luces. Para una prueba rápida, `600 24` en lugar de `1400 160`.
- `componer.mjs`: suma la sombra (teñida de índigo y fundida en los bordes), recorta y guarda el `.webp` con transparencia.

En Windows con Git Bash, usá rutas del tipo `C:/...` en vez de `/tmp`.
