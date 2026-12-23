"""Editable layer primitives shared by the built-in motion templates."""

INK = "#f2f6ff"
PANEL = "#17253a"


class Canvas:
    def __init__(self, title, seconds):
        self.title = title
        self.background = "#111a29"
        self.seconds = seconds
        self.layers = []
        self.text_fields = []
        self.image_slot = None

    def add(self, kind, name, box, color, start=0, *, motion="none", **style):
        x, y, w, h = box
        self.layers.append({
            "id": f"layer-{len(self.layers) + 1}", "group": "motion", "name": name, "type": kind,
            "x": x, "y": y, "w": w, "h": h, "color": color, "start": start, "motion": motion,
            "locked": False, **style,
        })

    def shape(self, name, box, color, start=0, *, shape="rect", **style):
        self.add("shape", name, box, color, start, shape=shape, **style)

    def text(self, name, text, box, size, color=INK, start=0, *, replaceable=True, **style):
        self.add("text", name, box, color, start, text=text, size=size, **style)
        if replaceable:
            self.text_fields.append(self.layers[-1]["id"])

    def replace_with_image(self, label, anchor, *sample_layers):
        self.image_slot = {
            "label": label,
            "layer": next(layer["id"] for layer in self.layers if layer["name"] == anchor),
            "omit": [layer["id"] for layer in self.layers if layer["name"] in sample_layers],
        }

    def plate(self, box=(210, 160, 1500, 700), color=PANEL):
        self.shape("动效底板", box, color, radius=28)

    def link(self, name, first, last, color, start=0, speed=.48, width=13):
        x1, y1 = first
        x2, y2 = last
        if x1 == x2:
            box = (x1 - 8, min(y1, y2), 16, abs(y2-y1))
            direction = "down" if y1 < y2 else "up"
            tilt = 0
        else:
            h = max(16, abs(y2-y1) / .88)
            w = abs(x2-x1) / .88
            box = (min(x1,x2) - w*.06, (y1+y2-h)/2, w, h)
            direction = "right" if x1 < x2 else "left"
            tilt = 100 * (y1-y2) / (.88*h) if x1 < x2 else 100 * (y2-y1) / (.88*h)
        self.shape(name, box, color, start, shape="line", stroke_width=width, line_tilt=tilt,
                   motion="trace", motion_duration=speed, motion_direction=direction, motion_ease="smooth")

    def project(self):
        return {"name": self.title, "ratio": "16:9", "scenes": [{
            "id": "example", "name": self.title, "duration": self.seconds, "bg": self.background,
            "groups": [{"id": "motion", "name": self.title}], "layers": self.layers,
        }]}
