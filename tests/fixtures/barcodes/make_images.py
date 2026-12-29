"""Generate deterministic greyscale PNG test fixtures for barcode reader runtime tests."""

from pathlib import Path
import struct
import sys
import zlib

L_CODES = (
    '0001101',
    '0011001',
    '0010011',
    '0111101',
    '0100011',
    '0110001',
    '0101111',
    '0111011',
    '0110111',
    '0001011',
)
R_CODES = tuple(''.join('1' if bit == '0' else '0' for bit in code) for code in L_CODES)
G_CODES = tuple(code[::-1] for code in R_CODES)
FIRST_DIGIT_PARITY = (
    'LLLLLL',
    'LLGLGG',
    'LLGGLG',
    'LLGGGL',
    'LGLLGG',
    'LGGLLG',
    'LGGGLL',
    'LGLGLG',
    'LGLGGL',
    'LGGLGL',
)

GF_POLY = 0x12D
DM_EXAMPLE_DATA = [142, 164, 186]
DM_EXAMPLE_ECC = [114, 25, 5, 88, 102]


def _ean13_check_digit(body):
    """Compute the GS1 modulo-10 check digit for the first 12 digits of an EAN-13 code."""
    total = sum(int(digit) * (1 if index % 2 == 0 else 3) for index, digit in enumerate(body))
    return (10 - total % 10) % 10


def ean13(digits):
    """Return a single 0/1 module row for a 13-digit EAN-13 barcode."""
    assert len(digits) == 13 and digits.isdigit(), f'expected 13 digits, got {digits!r}'
    assert int(digits[-1]) == _ean13_check_digit(digits[:12]), f'bad EAN-13 check digit in {digits!r}'
    parity = FIRST_DIGIT_PARITY[int(digits[0])]
    left = ''.join((L_CODES if kind == 'L' else G_CODES)[int(digit)] for kind, digit in zip(parity, digits[1:7]))
    right = ''.join(R_CODES[int(digit)] for digit in digits[7:])
    pattern = '101' + left + '01010' + right + '101'
    return [[int(bit) for bit in pattern]]


def upca(digits):
    """Return a single 0/1 module row for a 12-digit UPC-A barcode, encoded as EAN-13 with a leading 0."""
    assert len(digits) == 12 and digits.isdigit(), f'expected 12 digits, got {digits!r}'
    return ean13('0' + digits)


def _gf_mul(a, b):
    """Multiply two bytes in GF(256) modulo the Data Matrix primitive polynomial 0x12D."""
    result = 0
    while b:
        if b & 1:
            result ^= a
        a <<= 1
        if a & 0x100:
            a ^= GF_POLY
        b >>= 1
    return result


def _rs_ecc(data, count):
    """Compute Reed-Solomon error-correction codewords with generator roots 2^1..2^count."""
    gen = [1]
    root = 2
    for _ in range(count):
        nxt = [0] * (len(gen) + 1)
        for index, coef in enumerate(gen):
            nxt[index] ^= coef
            nxt[index + 1] ^= _gf_mul(coef, root)
        gen = nxt
        root = _gf_mul(root, 2)
    remainder = list(data) + [0] * count
    for index in range(len(data)):
        factor = remainder[index]
        if factor:
            for offset in range(1, len(gen)):
                remainder[index + offset] ^= _gf_mul(gen[offset], factor)
    return remainder[len(data):]


def _place_ecc200(codewords, nrow, ncol):
    """Place codeword bits into an ECC 200 mapping matrix using ISO/IEC 16022 Annex F."""
    grid = [[None] * ncol for _ in range(nrow)]

    def put_module(row, col, cw_index, bit_pos):
        if row < 0:
            row += nrow
            col += 4 - ((nrow + 4) % 8)
        if col < 0:
            col += ncol
            row += 4 - ((ncol + 4) % 8)
        grid[row][col] = (codewords[cw_index] >> (7 - bit_pos)) & 1

    def utah(row, col, cw_index):
        coords = (
            (row - 2, col - 2),
            (row - 2, col - 1),
            (row - 1, col - 2),
            (row - 1, col - 1),
            (row - 1, col),
            (row, col - 2),
            (row, col - 1),
            (row, col),
        )
        for bit_pos, (r, c) in enumerate(coords):
            put_module(r, c, cw_index, bit_pos)

    def corner1(cw_index):
        coords = ((nrow - 1, 0), (nrow - 1, 1), (nrow - 1, 2), (0, ncol - 2), (0, ncol - 1), (1, ncol - 1), (2, ncol - 1), (3, ncol - 1))
        for bit_pos, (r, c) in enumerate(coords):
            put_module(r, c, cw_index, bit_pos)

    def corner2(cw_index):
        coords = ((nrow - 3, 0), (nrow - 2, 0), (nrow - 1, 0), (0, ncol - 4), (0, ncol - 3), (0, ncol - 2), (0, ncol - 1), (1, ncol - 1))
        for bit_pos, (r, c) in enumerate(coords):
            put_module(r, c, cw_index, bit_pos)

    def corner3(cw_index):
        coords = ((nrow - 3, 0), (nrow - 2, 0), (nrow - 1, 0), (0, ncol - 2), (0, ncol - 1), (1, ncol - 1), (2, ncol - 1), (3, ncol - 1))
        for bit_pos, (r, c) in enumerate(coords):
            put_module(r, c, cw_index, bit_pos)

    def corner4(cw_index):
        coords = ((nrow - 1, 0), (nrow - 1, ncol - 1), (0, ncol - 3), (0, ncol - 2), (0, ncol - 1), (1, ncol - 3), (1, ncol - 2), (1, ncol - 1))
        for bit_pos, (r, c) in enumerate(coords):
            put_module(r, c, cw_index, bit_pos)

    cw_index = 0
    row = 4
    col = 0
    while True:
        if row == nrow and col == 0:
            corner1(cw_index)
            cw_index += 1
        if row == nrow - 2 and col == 0 and (ncol % 4):
            corner2(cw_index)
            cw_index += 1
        if row == nrow - 2 and col == 0 and (ncol % 8 == 4):
            corner3(cw_index)
            cw_index += 1
        if row == nrow + 4 and col == 2 and not (ncol % 8):
            corner4(cw_index)
            cw_index += 1
        while True:
            if row < nrow and col >= 0 and grid[row][col] is None:
                utah(row, col, cw_index)
                cw_index += 1
            row -= 2
            col += 2
            if not (row >= 0 and col < ncol):
                break
        row += 1
        col += 3
        while True:
            if row >= 0 and col < ncol and grid[row][col] is None:
                utah(row, col, cw_index)
                cw_index += 1
            row += 2
            col -= 2
            if not (row < nrow and col >= 0):
                break
        row += 3
        col += 1
        if not (row < nrow or col < ncol):
            break

    if grid[nrow - 1][ncol - 1] is None:
        grid[nrow - 1][ncol - 1] = 1
        grid[nrow - 2][ncol - 2] = 1
        grid[nrow - 1][ncol - 2] = 0
        grid[nrow - 2][ncol - 1] = 0

    assert cw_index == len(codewords), f'placed {cw_index} codewords, expected {len(codewords)}'
    return grid


def datamatrix_10x10(data, expected_ecc):
    """Return the 10x10 0/1 module matrix for an ECC 200 Data Matrix symbol with its finder pattern."""
    ecc = _rs_ecc(data, len(expected_ecc))
    assert ecc == list(expected_ecc), f'unexpected ECC: {ecc!r} != {list(expected_ecc)!r}'
    mapping = _place_ecc200(list(data) + ecc, 8, 8)
    size = 10
    matrix = [[0] * size for _ in range(size)]
    for col in range(size):
        matrix[0][col] = 1 if col % 2 == 0 else 0
        matrix[size - 1][col] = 1
    for row in range(size):
        matrix[row][0] = 1
        matrix[row][size - 1] = 1 if row % 2 == 1 else 0
    for row in range(8):
        for col in range(8):
            matrix[row + 1][col + 1] = mapping[row][col]
    return matrix


def no_code(width=200, height=140):
    """Return 8-bit greyscale rows with a smooth gradient, rectangles and a circle so no bar pattern appears."""
    rects = (
        (18, 22, 72, 54, 95),
        (126, 14, 170, 62, 130),
        (40, 88, 108, 119, 70),
        (146, 94, 182, 124, 180),
    )
    cx, cy, radius, circle_shade = 102, 64, 22, 55
    r_sq = radius * radius
    rows = []
    for y in range(height):
        line = bytearray(width)
        for x in range(width):
            shade = 200 + (45 * x) // (width - 1) - (55 * y) // (height - 1)
            for x0, y0, x1, y1, rect_shade in rects:
                if x0 <= x < x1 and y0 <= y < y1:
                    shade = rect_shade
            dx = x - cx
            dy = y - cy
            if dx * dx + dy * dy <= r_sq:
                shade = circle_shade
            line[x] = max(0, min(255, shade))
        rows.append(bytes(line))
    return rows


def scale_with_quiet_zone(rows, scale_x, scale_y, quiet_x, quiet_y):
    """Scale 0/1 module rows (black on white) and surround them with a white quiet zone in pixels."""
    width = len(rows[0]) * scale_x + 2 * quiet_x
    blank = bytes([255]) * width
    quiet_side = bytes([255]) * quiet_x
    output = [blank] * quiet_y
    for row in rows:
        scaled = quiet_side + b''.join(bytes([0 if module else 255]) * scale_x for module in row) + quiet_side
        output.extend([scaled] * scale_y)
    output.extend([blank] * quiet_y)
    return output


def _png_chunk(chunk_type, payload):
    """Pack a single PNG chunk with big-endian length and CRC32."""
    crc = zlib.crc32(chunk_type + payload) & 0xFFFFFFFF
    return struct.pack('>I', len(payload)) + chunk_type + payload + struct.pack('>I', crc)


def write_png(path, pixel_rows):
    """Write 8-bit greyscale pixel rows to a PNG file using filter 0 on every row."""
    height = len(pixel_rows)
    width = len(pixel_rows[0])
    assert all(len(row) == width for row in pixel_rows), 'all PNG rows must have the same width'
    ihdr = struct.pack('>IIBBBBB', width, height, 8, 0, 0, 0, 0)
    raw = b''.join(b'\x00' + bytes(row) for row in pixel_rows)
    idat = zlib.compress(raw)
    data = b'\x89PNG\r\n\x1a\n' + _png_chunk(b'IHDR', ihdr) + _png_chunk(b'IDAT', idat) + _png_chunk(b'IEND', b'')
    Path(path).write_bytes(data)


def main(argv):
    """Generate the four fixture PNGs in the target folder (default: the folder containing this script)."""
    folder = Path(argv[1]) if len(argv) > 1 else Path(__file__).resolve().parent
    folder.mkdir(parents=True, exist_ok=True)
    write_png(folder / 'ean13.png', scale_with_quiet_zone(ean13('4006381333931'), 3, 90, 12 * 3, 20))
    write_png(folder / 'upca.png', scale_with_quiet_zone(upca('036000291452'), 3, 90, 12 * 3, 20))
    write_png(folder / 'datamatrix.png', scale_with_quiet_zone(datamatrix_10x10(DM_EXAMPLE_DATA, DM_EXAMPLE_ECC), 8, 8, 4 * 8, 4 * 8))
    write_png(folder / 'no-code.png', no_code(200, 140))


if __name__ == '__main__':
    main(sys.argv)
