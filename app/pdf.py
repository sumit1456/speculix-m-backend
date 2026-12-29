"""A4 landscape vector reports. Native dependencies are loaded only on workers."""
from ctypes import byref, CDLL, c_char_p, c_double, c_int, c_void_p
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory

from .scoring import proficiency, report_proficiency

SKILLS = ("AI fluency", "Cyber safety", "Evidence verification", "Logical reasoning",
          "UX & design", "Data literacy", "Financial literacy")
COLORS = {"Emerging": "84b7ca", "Developing": "4699b0",
          "Proficient": "007bbc", "Advanced": "0c508e"}
INK, BLUE, GRAY = "0f2034", "006caf", "606d7a"


def bind(lib, name, result, *args):
    fn = getattr(lib, name)
    fn.restype, fn.argtypes = result, list(args)
    return fn


@lru_cache
def libraries():
    # Explicit signatures avoid relying on Python-version-specific native wheels.
    ptr, dbl, num, string = c_void_p, c_double, c_int, c_char_p
    cairo = CDLL("libcairo.so.2")
    pango = CDLL("libpangocairo-1.0.so.0")
    bind(cairo, "cairo_pdf_surface_create", ptr, string, dbl, dbl)
    bind(cairo, "cairo_create", ptr, ptr)
    bind(cairo, "cairo_surface_status", num, ptr)
    for name, args in {
        "destroy": (), "surface_destroy": (), "surface_finish": (), "fill": (),
        "stroke": (), "set_source_rgb": (dbl, dbl, dbl), "scale": (dbl, dbl),
        "move_to": (dbl, dbl), "line_to": (dbl, dbl), "set_line_width": (dbl,),
        "rectangle": (dbl, dbl, dbl, dbl), "arc": (dbl, dbl, dbl, dbl, dbl),
    }.items():
        bind(cairo, "cairo_" + name, None, ptr, *args)
    bind(pango, "pango_cairo_create_layout", ptr, ptr)
    bind(pango, "pango_cairo_show_layout", None, ptr, ptr)
    bind(pango, "pango_font_description_from_string", ptr, string)
    bind(pango, "pango_font_description_set_absolute_size", None, ptr, dbl)
    bind(pango, "pango_font_description_free", None, ptr)
    bind(pango, "pango_layout_set_font_description", None, ptr, ptr)
    bind(pango, "pango_layout_set_text", None, ptr, string, num)
    bind(pango, "pango_layout_set_width", None, ptr, num)
    bind(pango, "pango_layout_set_wrap", None, ptr, num)
    bind(pango, "pango_layout_get_pixel_size", None, ptr, ptr, ptr)
    bind(pango, "g_object_unref", None, ptr)
    return cairo, pango


def render(job):
    c, p = libraries()
    with TemporaryDirectory() as directory:
        path = Path(directory) / "report.pdf"
        surface = c.cairo_pdf_surface_create(bytes(path), 841.89, 595.28)
        ctx = c.cairo_create(surface)
        try:
            c.cairo_scale(ctx, 841.89 / 900, 595.28 / 636)
            draw(c, p, ctx, job)
        finally:
            c.cairo_destroy(ctx)
            c.cairo_surface_finish(surface)
            status = c.cairo_surface_status(surface)
            c.cairo_surface_destroy(surface)
        if status:
            raise RuntimeError("PDF output failed")
        return path.read_bytes()


def draw(c, p, ctx, job):
    def color(rgb):
        c.cairo_set_source_rgb(ctx, *(v / 255 for v in bytes.fromhex(rgb)))

    def box(x, y, w, h, rgb):
        color(rgb)
        c.cairo_rectangle(ctx, x, y, w, h)
        c.cairo_fill(ctx)

    def line(points, rgb="3d9fc3", width=1):
        color(rgb)
        c.cairo_set_line_width(ctx, width)
        c.cairo_move_to(ctx, *points[0])
        for point in points[1:]:
            c.cairo_line_to(ctx, *point)
        c.cairo_stroke(ctx)

    def text(x, y, value, size=12, rgb=INK, bold=False, width=600, height=50):
        layout = p.pango_cairo_create_layout(ctx)
        font = p.pango_font_description_from_string(b"Liberation Sans Bold" if bold else b"Liberation Sans")
        try:
            p.pango_layout_set_text(layout, " ".join(str(value).replace("\0", "").split()).encode(), -1)
            p.pango_layout_set_width(layout, width * 1024)
            p.pango_layout_set_wrap(layout, 2)
            h = c_int()
            while True:
                p.pango_font_description_set_absolute_size(font, size * 1024)
                p.pango_layout_set_font_description(layout, font)
                p.pango_layout_get_pixel_size(layout, None, byref(h))
                if h.value <= height or size <= 7:
                    break
                size -= 1
            color(rgb)
            c.cairo_move_to(ctx, x, y)
            p.pango_cairo_show_layout(ctx, layout)
        finally:
            p.pango_font_description_free(font)
            p.g_object_unref(layout)

    classic = job["style"] == "classic"
    bg = "f4f6fa" if classic else "ffffff"
    box(0, 0, 900, 636, bg)
    if classic:
        for d, rgb in [(25, INK), (31, "3d9fc3")]:
            line([(48,d),(852,d),(900-d,48),(900-d,588),(852,636-d),
                  (48,636-d),(d,588),(d,48),(48,d)], rgb, 1.4)
        for flip_x in (False, True):
            for flip_y in (False, True):
                def corner(x, y):
                    return (900-x if flip_x else x, 636-y if flip_y else y)
                line([corner(31,96),corner(41,86),corner(41,55),corner(55,41),corner(93,41)])
                line([corner(76,31),corner(83,37),corner(139,37)])
                for x,y in [(93,41),(139,37)]:
                    c.cairo_arc(ctx,*corner(x,y),2,0,6.284)
                    c.cairo_fill(ctx)
    total, label = report_proficiency(job["scores"])
    text(74,55,"DIGITAL",15,INK,True)
    line([(164,69),(169,59)],"1aa2d1",11)
    text(74,71,"SPORTS DAY",15,INK,True)
    text(220,52,"DIGITAL SKILLS REPORT",21,INK,True)
    text(220,79,job["event"],12,GRAY,width=596,height=21)
    box(74,105,752,1 if classic else 3,"dce2e9" if classic else BLUE)
    text(74,120,"STUDENT",10,BLUE,True)
    text(74,136,job["name"],27,INK,True,445,35)
    text(74,174,f"Grade {job['grade']} · {job['roll']}",13,GRAY,width=445,height=24)
    box(537,121,1,69,"dde3e9")
    text(560,120,"OVERALL PROFICIENCY",10,BLUE,True)
    text(560,131,total,37,INK,True)
    text(563+21*len(str(total)),149,"/100",17,GRAY,True)
    text(560,173,label,13,BLUE,True)
    text(74,212,"SKILL PROFILE",10,BLUE,True)
    text(740,212,"Scores out of 100",10,GRAY)
    for i, score in enumerate(job["scores"]):
        x, y = 74 + 401*(i%2), 240 + 63*(i//2)
        band = proficiency(score)
        text(x,y,SKILLS[i],15,INK,True)
        text(x+350-len(str(score))*9,y,score,15,INK,True)
        box(x,y+25,350,8,"e1e8f0")
        box(x,y+25,3.5*score,8,COLORS[band])
        if classic:
            for segment in range(1,5):
                box(x+70*segment,y+25,1.5,8,bg)
        text(x,y+36,band,11,COLORS[band] if score>=60 else "326b81",True)
    text(475,429,"Next step",15,INK,True)
    text(475,453,job["next_step"] or "—",11,GRAY,width=350,height=48)
    box(74,508,752,1,"dce2e9")
    text(74,522,"PROFICIENCY SCALE",10,BLUE,True)
    for i,(band,rgb) in enumerate(COLORS.items()):
        x=74+190*i
        box(x,543,8,8,rgb)
        text(x+14,540,("0–39","40–59","60–79","80–100")[i],11,INK,True)
        text(x+65,540,band,11,GRAY)
    text(74,569,"Scores reflect assessed task performance, not fixed aptitude.",10,GRAY)
