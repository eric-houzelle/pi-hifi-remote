"""QR code d'un texte court, dessiné sans dépendance (norme ISO/IEC 18004).

Seulement ce qu'il faut pour une adresse : texte en octets UTF-8, correction d'erreurs M
(environ 15 % du dessin peut manquer), versions 1 à 10, soit 213 octets au plus.
"""

# Pour chaque version : octets de correction par bloc, puis octets de données de chaque bloc.
BLOCKS = {
    1: (10, [16]), 2: (16, [28]), 3: (26, [44]), 4: (18, [32] * 2), 5: (24, [43] * 2),
    6: (16, [27] * 4), 7: (18, [31] * 4), 8: (22, [38] * 2 + [39] * 2),
    9: (22, [36] * 3 + [37] * 2), 10: (26, [43] * 4 + [44]),
}
# Centres des motifs d'alignement, en ligne comme en colonne.
ALIGNMENT = {1: [], 2: [6, 18], 3: [6, 22], 4: [6, 26], 5: [6, 30], 6: [6, 34],
             7: [6, 22, 38], 8: [6, 24, 42], 9: [6, 26, 46], 10: [6, 28, 50]}

MASKS = [
    lambda y, x: (y + x) % 2 == 0,
    lambda y, x: y % 2 == 0,
    lambda y, x: x % 3 == 0,
    lambda y, x: (y + x) % 3 == 0,
    lambda y, x: (y // 2 + x // 3) % 2 == 0,
    lambda y, x: y * x % 2 + y * x % 3 == 0,
    lambda y, x: (y * x % 2 + y * x % 3) % 2 == 0,
    lambda y, x: ((y + x) % 2 + y * x % 3) % 2 == 0,
]


def matrix(text):
    """Les lignes du QR code, True pour un module noir, sans la marge blanche."""
    data = text.encode("utf-8")
    for version, (_, blocks) in BLOCKS.items():
        length_bits = 8 if version < 10 else 16
        if 4 + length_bits + 8 * len(data) <= 8 * sum(blocks):
            break
    else:
        raise ValueError("texte trop long pour un QR code")
    bits = _bits(_codewords(data, version, length_bits))
    base, reserved = _patterns(version)
    _place(base, reserved, bits)
    candidates = (_masked(base, reserved, version, mask) for mask in range(8))
    return [[bool(cell) for cell in row] for row in min(candidates, key=_penalty)]


def svg(text, margin=4):
    """Une image autonome, noir sur blanc, un module par unité."""
    rows = matrix(text)
    side = len(rows) + 2 * margin
    path = "".join(f"M{x + margin} {y + margin}h1v1h-1z"
                   for y, row in enumerate(rows) for x, dark in enumerate(row) if dark)
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {side} {side}" shape-rendering="crispEdges">'
            f'<path fill="#fff" d="M0 0h{side}v{side}H0z"/><path d="{path}"/></svg>')


# -- Données et correction d'erreurs -----------------------------------------
def _bits(codewords):
    return [byte >> i & 1 for byte in codewords for i in range(7, -1, -1)]


def _codewords(data, version, length_bits):
    """Les octets à dessiner : données et correction, blocs entrelacés."""
    ecc_size, blocks = BLOCKS[version]
    capacity = sum(blocks)
    # Mode « octets » (0100), longueur, données, puis des zéros jusqu'à l'octet suivant.
    stream = (0b0100 << length_bits | len(data)) << 8 * len(data) | int.from_bytes(data, "big")
    used = 4 + length_bits + 8 * len(data)
    filled = (used + min(4, 8 * capacity - used) + 7) // 8
    words = list((stream << 8 * filled - used).to_bytes(filled, "big"))
    words += [(0xEC, 0x11)[i % 2] for i in range(capacity - filled)]

    pieces, start = [], 0
    for size in blocks:
        pieces.append(words[start:start + size])
        start += size
    out = [piece[i] for i in range(max(blocks)) for piece in pieces if i < len(piece)]
    corrections = [_correction(piece, ecc_size) for piece in pieces]
    return out + [c[i] for i in range(ecc_size) for c in corrections]


def _multiply(a, b):
    """Produit dans le corps à 256 éléments du QR code (polynôme 0x11D)."""
    product = 0
    while b:
        if b & 1:
            product ^= a
        a = a << 1 ^ (0x11D if a & 0x80 else 0)
        b >>= 1
    return product


def _correction(words, size):
    """Reed-Solomon : reste de la division par (x - 1)(x - 2)(x - 4)..., `size` facteurs."""
    generator, root = [1], 1
    for _ in range(size):
        generator = [a ^ _multiply(b, root) for a, b in zip(generator + [0], [0] + generator)]
        root = _multiply(root, 2)
    rest = [0] * size
    for word in words:
        factor = word ^ rest[0]
        rest = [a ^ _multiply(factor, g) for a, g in zip(rest[1:] + [0], generator[1:])]
    return rest


# -- Dessin --------------------------------------------------------------------
def _patterns(version):
    """Les motifs fixes, et la carte des modules qui ne portent pas de données."""
    side = 17 + 4 * version
    grid = [[0] * side for _ in range(side)]
    reserved = [[False] * side for _ in range(side)]

    def put(y, x, dark):
        if 0 <= y < side and 0 <= x < side:
            grid[y][x], reserved[y][x] = int(dark), True

    for i in range(side):  # pointillés entre les repères
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    centers = ALIGNMENT[version]
    corners = {(6, 6), (6, side - 7), (side - 7, 6)}
    for cy in centers:
        for cx in centers:
            if (cy, cx) not in corners:
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        put(cy + dy, cx + dx, max(abs(dy), abs(dx)) != 1)
    for cy, cx in ((3, 3), (3, side - 4), (side - 4, 3)):  # repères, avec leur bord blanc
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                put(cy + dy, cx + dx, max(abs(dy), abs(dx)) not in (2, 4))
    _write_format(put, side, 0)  # réserve la place ; le vrai contenu dépend du masque
    if version >= 7:
        info = version << 12 | _remainder(version, 0x1F25, 12)
        for i in range(18):
            put(i // 3, side - 11 + i % 3, info >> i & 1)
            put(side - 11 + i % 3, i // 3, info >> i & 1)
    return grid, reserved


def _remainder(value, polynomial, degree):
    """Reste binaire (code BCH) qui protège le format et le numéro de version."""
    value <<= degree
    while value.bit_length() > degree:
        value ^= polynomial << value.bit_length() - degree - 1
    return value


def _write_format(put, side, mask):
    # Correction M = 00 : il ne reste que le numéro du masque.
    info = (mask << 10 | _remainder(mask, 0x537, 10)) ^ 0x5412
    for i in range(15):
        dark = info >> i & 1
        put(i if i < 6 else i + 1 if i < 8 else side - 15 + i, 8, dark)
        put(8, side - 1 - i if i < 8 else 7 if i == 8 else 14 - i, dark)
    put(side - 8, 8, 1)


def _place(grid, reserved, bits):
    """Remplit les colonnes deux par deux, de droite à gauche, en montant puis en descendant."""
    side, position, up = len(grid), 0, True
    for right in (x for x in range(side - 1, 0, -2)):
        if right <= 6:
            right -= 1  # la colonne des pointillés est sautée
        for y in range(side - 1, -1, -1) if up else range(side):
            for x in (right, right - 1):
                if not reserved[y][x]:
                    if position < len(bits):
                        grid[y][x] = bits[position]
                    position += 1
        up = not up


def _masked(base, reserved, version, mask):
    side = len(base)
    grid = [[cell ^ (not reserved[y][x] and MASKS[mask](y, x)) for x, cell in enumerate(row)]
            for y, row in enumerate(base)]

    def put(y, x, dark):
        grid[y][x] = dark
    _write_format(put, side, mask)
    return grid


def _penalty(grid):
    """Ce qui gêne la lecture : plages unies, faux repères, déséquilibre. Le masque le plus bas gagne."""
    side, score = len(grid), 0
    for line in [*grid, *zip(*grid)]:
        text = "".join("1" if cell else "0" for cell in line)
        run = 1
        for before, cell in zip(text, text[1:] + " "):
            if cell == before:
                run += 1
            else:
                score += run - 2 if run >= 5 else 0
                run = 1
        for start in range(side - 6):
            if text[start:start + 7] == "1011101":
                # Le blanc autour du code compte aussi.
                before, after = text[max(start - 4, 0):start], text[start + 7:start + 11]
                if "1" not in before or "1" not in after:
                    score += 40
    for y in range(side - 1):
        for x in range(side - 1):
            if grid[y][x] == grid[y][x + 1] == grid[y + 1][x] == grid[y + 1][x + 1]:
                score += 3
    dark = sum(map(sum, grid))
    return score + abs(20 * dark - 10 * side * side) // (side * side) * 10
