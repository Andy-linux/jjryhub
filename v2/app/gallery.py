"""Synthetic fixtures for the public gallery and the three-item import example."""
from functools import cache
from io import BytesIO
from PIL import Image, ImageDraw

SIZE = 418


def tile(n):
    canvas = Image.new('RGB', (SIZE, SIZE), (
        '#ffdb92', '#e9abb1', '#95b7a5', '#fffde4', '#98cacc',
        '#d7cdad', '#ffebce', '#c95040', '#4a4159')[n-1])
    d = ImageDraw.Draw(canvas)
    box, oval = d.rectangle, d.ellipse
    cream, orange, wood = '#fff4d8', '#f66b26', '#985732'
    if n in (1, 5):
        color = '#2554a6' if n == 1 else cream
        if n == 5:
            box((0, 210, 417, 417), wood)
            box((85, 0, 97, 210), cream)
        oval((228, 150, 351, 285), outline=color, width=24)
        d.rounded_rectangle((98, 135, 278, 329), 44, color)
        oval((98, 104, 278, 178), color)
        oval((111, 115, 265, 166), '#513426')
        if n == 1:
            d.line((178, 365, 346, 324), '#a6afbd', 13)
            oval((311, 299, 383, 346), '#bccad3')
    elif n in (2, 9):
        x = 200 if n == 2 else 143
        box((x-16, 170, x+16, 369), orange)
        oval((x-90, 347, x+90, 381), orange)
        d.pieslice((x-140, 34, x+140, 342), 180, 360, '#ff9b39')
        if n == 9:
            for i, c in enumerate([cream, wood, '#e19368']):
                box((213, 271+i*34, 376, 302+i*34), c)
    elif n == 3:
        for x, y in [(97, 135), (187, 67), (302, 109)]:
            d.line((x, y, 205, 271), '#31584c', 8)
            oval((x-42, y-42, x+42, y+42), cream)
            oval((x-13, y-13, x+13, y+13), '#e9a419')
        d.rounded_rectangle((127, 212, 282, 373), 50, '#114b43')
    elif n == 4:
        for x in range(0, SIZE, 62):
            box((x, 0, x+30, 417), '#4c7da8')
        oval((46, 54, 283, 291), orange)
        oval((147, 148, 374, 375), cream)
        for a in range(0, 360, 45):
            d.pieslice((157, 158, 364, 365), a, a+41, '#ff9323')
    elif n == 6:
        d.rounded_rectangle((58, 63, 240, 282), 60, outline=wood, width=20)
        for x in (67, 241):
            box((x, 233, x+22, 375), wood)
        box((55, 215, 278, 248), '#c58548')
        oval((289, 165, 371, 308), '#37795b')
        box((281, 294, 380, 375), '#bd6847')
    elif n == 7:
        oval((85, 65, 333, 313), '#4589c8')
        box((85, 189, 333, 417), '#4589c8')
        oval((152, 140, 201, 189), cream)
    else:
        box((88, 92, 138, 137), '#34343a')
        d.rounded_rectangle((43, 112, 375, 309), 14, '#dfdad2')
        box((43, 164, 375, 284), '#25262a')
        oval((140, 136, 298, 294), '#111622', '#90918c', 10)
        oval((178, 165, 213, 200), '#748597')
    return canvas


def boat():
    """Procedural fixture for a clean checkout without a local photo set."""
    image = Image.new('RGB', (SIZE, SIZE), '#173249')
    draw = ImageDraw.Draw(image)
    draw.ellipse((285,42,352,109), '#fbe2ad')
    draw.rectangle((0,227,418,418), '#26677b')
    draw.arc((-67,130,485,453),180,360,'#73918d',42)
    draw.polygon([(70,286),(338,286),(297,333),(120,333)], '#e6af77')
    draw.polygon([(129,286),(220,197),(220,286)], '#fff1c9')
    draw.polygon([(220,197),(282,286),(220,286)], '#eac397')
    return image


def png(image):
    buf = BytesIO()
    image.save(buf, 'PNG')
    return buf.getvalue()


@cache
def lookbook():
    sheet = Image.new('RGB', (3*SIZE, 3*SIZE))
    for i in range(9):
        sheet.paste(tile(i+1), (i%3*SIZE, i//3*SIZE))
    return png(sheet)
