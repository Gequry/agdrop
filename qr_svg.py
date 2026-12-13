"""
Zero-dependency QR Code SVG generator (ISO/IEC 18004, Byte mode, ECC Level L, Versions 1-4).
Supports URLs up to 78 bytes (plenty for LAN URLs like http://192.168.1.100:8080).
"""

# Version parameters for ECC Level L:
# (version, size, data_codewords, ec_codewords, alignment_positions)
_VERSIONS = [
    (1, 21, 19, 7, []),
    (2, 25, 34, 10, [6, 18]),
    (3, 29, 55, 15, [6, 22]),
    (4, 33, 80, 20, [6, 26]),
]

# GF(256) with primitive polynomial 0x11D
_EXP = [0] * 512
_LOG = [0] * 256
_v = 1
for _i in range(255):
    _EXP[_i] = _v
    _LOG[_v] = _i
    _v <<= 1
    if _v & 0x100:
        _v ^= 0x11D
for _i in range(255, 512):
    _EXP[_i] = _EXP[_i - 255]


def _gf_mul(a, b):
    if a == 0 or b == 0:
        return 0
    return _EXP[_LOG[a] + _LOG[b]]


def _rs_generator(degree):
    poly = [1]
    for i in range(degree):
        next_poly = [0] * (len(poly) + 1)
        factor = _EXP[i]
        for j, coef in enumerate(poly):
            next_poly[j] ^= coef
            next_poly[j + 1] ^= _gf_mul(coef, factor)
        poly = next_poly
    return poly


def _rs_encode(data, ec_count):
    gen = _rs_generator(ec_count)
    rem = list(data) + [0] * ec_count
    for i in range(len(data)):
        coef = rem[i]
        if coef != 0:
            for j in range(1, len(gen)):
                rem[i + j] ^= _gf_mul(gen[j], coef)
    return rem[len(data):]


def _encode_data(payload_bytes, data_codewords):
    bits = []

    def push(val, count):
        for i in range(count - 1, -1, -1):
            bits.append((val >> i) & 1)

    # Mode indicator: Byte mode (0100)
    push(0b0100, 4)
    # Character count indicator (8 bits for versions 1-9)
    push(len(payload_bytes), 8)
    for b in payload_bytes:
        push(b, 8)

    capacity_bits = data_codewords * 8
    # Terminator (up to 4 zero bits)
    term_len = min(4, capacity_bits - len(bits))
    push(0, term_len)
    # Pad to byte boundary
    while len(bits) % 8 != 0:
        bits.append(0)

    out = []
    for i in range(0, len(bits), 8):
        byte = 0
        for b in bits[i:i + 8]:
            byte = (byte << 1) | b
        out.append(byte)

    pad_bytes = [0xEC, 0x11]
    idx = 0
    while len(out) < data_codewords:
        out.append(pad_bytes[idx % 2])
        idx += 1
    return out


def _format_bits(ec_level_bits, mask):
    # Level L = 01
    data = (ec_level_bits << 3) | mask
    rem = data << 10
    gen = 0b10100110111
    for i in range(4, -1, -1):
        if rem & (1 << (i + 10)):
            rem ^= gen << i
    combined = ((data << 10) | rem) ^ 0b101010000010010
    return combined


def _place_finder(matrix, reserved, top, left):
    size = len(matrix)
    for r in range(-1, 8):
        for c in range(-1, 8):
            rr = top + r
            cc = left + c
            if 0 <= rr < size and 0 <= cc < size:
                if 0 <= r <= 6 and 0 <= c <= 6:
                    dark = (
                        r in (0, 6)
                        or c in (0, 6)
                        or (2 <= r <= 4 and 2 <= c <= 4)
                    )
                else:
                    dark = False
                matrix[rr][cc] = 1 if dark else 0
                reserved[rr][cc] = True


def _place_alignment(matrix, reserved, center_r, center_c):
    for r in range(-2, 3):
        for c in range(-2, 3):
            rr = center_r + r
            cc = center_c + c
            dark = max(abs(r), abs(c)) in (0, 2)
            matrix[rr][cc] = 1 if dark else 0
            reserved[rr][cc] = True


def _apply_format(matrix, fmt):
    size = len(matrix)
    # 15 bits, MSB is bit 14, LSB is bit 0
    def bit(i):
        return (fmt >> i) & 1

    # Around top-left finder
    coords1 = [
        (8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8),
        (7, 8), (5, 8), (4, 8), (3, 8), (2, 8), (1, 8), (0, 8),
    ]
    for idx, (r, c) in enumerate(coords1):
        matrix[r][c] = bit(14 - idx)

    # Bottom-left & top-right
    coords2 = [
        (size - 1, 8), (size - 2, 8), (size - 3, 8), (size - 4, 8),
        (size - 5, 8), (size - 6, 8), (size - 7, 8),
        (8, size - 8), (8, size - 7), (8, size - 6), (8, size - 5),
        (8, size - 4), (8, size - 3), (8, size - 2), (8, size - 1),
    ]
    for idx, (r, c) in enumerate(coords2):
        matrix[r][c] = bit(14 - idx)


def _mask_cond(mask, r, c):
    if mask == 0:
        return (r + c) % 2 == 0
    if mask == 1:
        return r % 2 == 0
    if mask == 2:
        return c % 3 == 0
    if mask == 3:
        return (r + c) % 3 == 0
    if mask == 4:
        return ((r // 2) + (c // 3)) % 2 == 0
    if mask == 5:
        return ((r * c) % 2 + (r * c) % 3) == 0
    if mask == 6:
        return (((r * c) % 2 + (r * c) % 3) % 2) == 0
    return (((r + c) % 2 + (r * c) % 3) % 2) == 0


def _penalty(matrix):
    size = len(matrix)
    score = 0
    # Rule 1: adjacent modules in row/col
    for r in range(size):
        run = 1
        for c in range(1, size):
            if matrix[r][c] == matrix[r][c - 1]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    for c in range(size):
        run = 1
        for r in range(1, size):
            if matrix[r][c] == matrix[r - 1][c]:
                run += 1
            else:
                if run >= 5:
                    score += 3 + (run - 5)
                run = 1
        if run >= 5:
            score += 3 + (run - 5)
    # Rule 2: 2x2 blocks
    for r in range(size - 1):
        for c in range(size - 1):
            v = matrix[r][c]
            if v == matrix[r][c + 1] == matrix[r + 1][c] == matrix[r + 1][c + 1]:
                score += 3
    return score


def generate_qr_matrix(text):
    payload = text.encode("utf-8")
    chosen = None
    for ver in _VERSIONS:
        # 2 bytes overhead (4-bit mode + 8-bit length + 4-bit terminator = 16 bits)
        if len(payload) <= ver[2] - 2:
            chosen = ver
            break
    if chosen is None:
        raise ValueError("Text too long for QR versions 1-4")

    version, size, data_cw, ec_cw, align_pos = chosen
    data = _encode_data(payload, data_cw)
    ec = _rs_encode(data, ec_cw)
    codewords = data + ec

    matrix = [[0] * size for _ in range(size)]
    reserved = [[False] * size for _ in range(size)]

    # Finder patterns
    _place_finder(matrix, reserved, 0, 0)
    _place_finder(matrix, reserved, 0, size - 7)
    _place_finder(matrix, reserved, size - 7, 0)

    # Alignment patterns
    for r in align_pos:
        for c in align_pos:
            if not reserved[r][c]:
                _place_alignment(matrix, reserved, r, c)

    # Timing patterns
    for i in range(8, size - 8):
        val = 1 if i % 2 == 0 else 0
        if not reserved[6][i]:
            matrix[6][i] = val
            reserved[6][i] = True
        if not reserved[i][6]:
            matrix[i][6] = val
            reserved[i][6] = True

    # Dark module
    matrix[4 * version + 9][8] = 1
    reserved[4 * version + 9][8] = True

    # Reserve format info areas
    for i in range(9):
        if i != 6:
            reserved[8][i] = True
            reserved[i][8] = True
    for i in range(8):
        reserved[8][size - 1 - i] = True
        reserved[size - 1 - i][8] = True

    # Place data bits in zigzag
    bits = []
    for cw in codewords:
        for b in range(7, -1, -1):
            bits.append((cw >> b) & 1)

    bit_idx = 0
    col = size - 1
    upward = True
    while col > 0:
        if col == 6:
            col -= 1
        rows = range(size - 1, -1, -1) if upward else range(size)
        for r in rows:
            for dc in (0, -1):
                c = col + dc
                if not reserved[r][c]:
                    matrix[r][c] = bits[bit_idx] if bit_idx < len(bits) else 0
                    bit_idx += 1
        upward = not upward
        col -= 2

    # Choose best mask
    best_matrix = None
    best_score = None
    for mask in range(8):
        cand = [row[:] for row in matrix]
        for r in range(size):
            for c in range(size):
                if not reserved[r][c] and _mask_cond(mask, r, c):
                    cand[r][c] ^= 1
        fmt = _format_bits(0b01, mask)
        _apply_format(cand, fmt)
        sc = _penalty(cand)
        if best_score is None or sc < best_score:
            best_score = sc
            best_matrix = cand

    return best_matrix


def generate_qr_svg(text, border=3):
    matrix = generate_qr_matrix(text)
    size = len(matrix)
    total = size + border * 2
    paths = []
    for r in range(size):
        row = matrix[r]
        c = 0
        while c < size:
            if row[c]:
                start = c
                while c < size and row[c]:
                    c += 1
                width = c - start
                paths.append("M%d %dh%dv1h-%dz" % (start + border, r + border, width, width))
            else:
                c += 1
    d = "".join(paths)
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 %d %d" '
        'shape-rendering="crispEdges" role="img" aria-label="QR Kod">'
        '<rect width="100%%" height="100%%" fill="#ffffff"/>'
        '<path d="%s" fill="#0f172a"/>'
        '</svg>'
    ) % (total, total, d)
