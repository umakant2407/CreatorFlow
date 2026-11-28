from manim import *

# Vertical illustrated explainer, inspired by the user's sample's route-map language.
config.frame_width = 9
config.frame_height = 16
config.pixel_width = 720
config.pixel_height = 1280
config.frame_rate = 30

BG = "#0D1723"
PANEL = "#152336"
ROAD = "#314154"
LANE = "#74879B"
INK = "#F5F7FA"
CYAN = "#73C9FF"
ORANGE = "#FF8A32"
GREEN = "#79D9B4"
RED = "#FF6D7A"
MUTED = "#A9B7C6"
FONT = "Arial"

class RedisCacheInvalidation(Scene):
    def construct(self):
        self.camera.background_color = BG
        brand = Text("SDE SWITCH ROOM", font=FONT, font_size=18, color=INK, weight=BOLD)
        brand.move_to(LEFT * 1.85 + UP * 7.18)
        section = Text("FIELD NOTES / 009", font=FONT, font_size=11, color=MUTED, weight=BOLD)
        section.next_to(brand, DOWN, buff=0.11).align_to(brand, LEFT)
        badge = RoundedRectangle(width=1.8, height=0.54, corner_radius=0.25, color=ORANGE, fill_color=ORANGE, fill_opacity=1, stroke_width=0)
        badge.move_to(RIGHT * 2.9 + UP * 7.14)
        badge_text = Text("REDIS", font=FONT, font_size=17, color=BG, weight=BOLD).move_to(badge)
        rule = Line(LEFT * 3.95 + UP * 6.62, RIGHT * 3.95 + UP * 6.62, color="#526174", stroke_width=1.3)
        headline = Text("Fast reads with Redis", font=FONT, font_size=32, color=INK, weight=BOLD)
        headline.move_to(UP * 5.9)
        footer = Text("ENGINEERING, MADE VISIBLE.", font=FONT, font_size=12, color=MUTED, weight=BOLD)
        footer.move_to(DOWN * 7.38)
        self.add(brand, section, badge, badge_text, rule, headline, footer)

        board = Polygon(
            LEFT * 3.95 + UP * 4.35,
            RIGHT * 3.95 + UP * 4.0,
            RIGHT * 3.8 + DOWN * 4.4,
            LEFT * 3.85 + DOWN * 4.05,
            stroke_width=0,
            fill_color=PANEL,
            fill_opacity=1,
        )
        board.set_z_index(0)
        self.add(board)

        app = self.node("APPLICATION", "GET /product", CYAN, LEFT * 2 + UP * 2.05)
        cache = self.node("REDIS CACHE", "key → $20", ORANGE, RIGHT * 2)
        db = self.node("SOURCE DATABASE", "product → $20", GREEN, LEFT * 2 + DOWN * 2.65)

        road1_points = [LEFT * 0.4 + UP * 2.05, RIGHT * 0.95 + UP * 2.05, RIGHT * 0.95, RIGHT * 0.4]
        road2_points = [RIGHT * 2 + DOWN * 0.65, RIGHT * 2 + DOWN * 1.35, LEFT * 2 + DOWN * 1.35, LEFT * 2 + DOWN * 2.0]
        road1, lane1 = self.road(road1_points)
        road2, lane2 = self.road(road2_points)
        self.add(road1, road2, lane1, lane2)
        for obj in (app, cache, db):
            obj.set_z_index(2)

        callout = self.callout("CACHE HIT  ·  $20", GREEN, UP * 3.55)
        self.play(FadeIn(callout, shift=DOWN * 0.1), FadeIn(app), FadeIn(cache), FadeIn(db), run_time=0.8)
        packet = Dot(radius=0.095, color=GREEN).set_z_index(5).move_to(road1_points[0])
        self.play(FadeIn(packet), MoveAlongPath(packet, VMobject().set_points_as_corners(road1_points), rate_func=linear), run_time=1.25)
        self.play(Indicate(cache, color=GREEN), run_time=0.5)
        self.wait(5.65)  # First narration segment has room to breathe.

        headline_next = Text("Cached data can go stale", font=FONT, font_size=32, color=INK, weight=BOLD).move_to(headline)
        self.play(Transform(headline, headline_next), FadeOut(packet), run_time=0.4)
        db_new_value = Text("product → $24", font=FONT, font_size=16, color=GREEN).move_to(db[2])
        self.play(Transform(db[2], db_new_value), run_time=0.7)
        stale_x = Cross(cache[0], stroke_color=RED, stroke_width=5)
        stale_tag = self.callout("CACHE IS OLD", RED, UP * 3.55)
        self.play(Create(stale_x), Transform(callout, stale_tag), run_time=0.7)
        self.wait(6.35)

        headline_next = Text("Invalidate, then refill", font=FONT, font_size=32, color=INK, weight=BOLD).move_to(headline)
        self.play(Transform(headline, headline_next), run_time=0.4)
        miss_tag = self.callout("CACHE MISS", ORANGE, UP * 3.55)
        self.play(FadeOut(stale_x), cache[2].animate.set_opacity(0), Transform(callout, miss_tag), run_time=0.55)
        back_points = list(reversed(road2_points))
        packet2 = Dot(radius=0.095, color=ORANGE).set_z_index(5).move_to(back_points[0])
        self.play(FadeIn(packet2), MoveAlongPath(packet2, VMobject().set_points_as_corners(back_points), rate_func=linear), run_time=1.0)
        fresh_cache_value = Text("key → $24", font=FONT, font_size=16, color=GREEN).move_to(cache[2])
        packet3 = Dot(radius=0.095, color=GREEN).set_z_index(5).move_to(road2_points[-1])
        self.play(Transform(db[2], Text("product → $24", font=FONT, font_size=16, color=GREEN).move_to(db[2])), FadeIn(fresh_cache_value), FadeIn(packet3), run_time=0.45)
        self.play(MoveAlongPath(packet3, VMobject().set_points_as_corners(road2_points), rate_func=linear), run_time=1.0)
        self.play(FadeOut(packet2), FadeOut(packet3), Indicate(cache, color=GREEN), run_time=0.55)
        self.wait(6.05)

        headline_next = Text("Choose a strategy", font=FONT, font_size=32, color=INK, weight=BOLD).move_to(headline)
        self.play(Transform(headline, headline_next), FadeOut(callout), FadeOut(app), FadeOut(cache), FadeOut(db), FadeOut(road1), FadeOut(road2), FadeOut(lane1), FadeOut(lane2), run_time=0.55)
        cards = VGroup(
            self.strategy("TTL", "expire after a set time", CYAN),
            self.strategy("After write", "invalidate when data changes", ORANGE),
            self.strategy("Change event", "react to an update", GREEN),
        ).arrange(DOWN, buff=0.42).move_to(DOWN * 0.15)
        for card in cards:
            self.play(FadeIn(card, shift=UP * 0.1), run_time=0.65)
        tradeoff = Text("FRESHNESS  ·  LOAD  ·  COMPLEXITY", font=FONT, font_size=14, color=MUTED, weight=BOLD)
        tradeoff.move_to(DOWN * 3.45)
        takeaway = self.callout("Keep it reliably in sync", GREEN, DOWN * 5.15, width=5.9)
        self.play(FadeIn(tradeoff), FadeIn(takeaway, shift=UP * 0.1), run_time=0.6)
        self.wait(14.0)

    @staticmethod
    def node(title, detail, color, point):
        rect = RoundedRectangle(width=3.2, height=1.3, corner_radius=0.18, color=color, stroke_width=2.6)
        rect.set_fill("#111D2B", opacity=1).move_to(point)
        head = Text(title, font=FONT, font_size=15, color=color, weight=BOLD).move_to(point + UP * 0.22)
        value = Text(detail, font=FONT, font_size=15, color=INK).move_to(point + DOWN * 0.22)
        return VGroup(rect, head, value)

    @staticmethod
    def road(points):
        path = VMobject().set_points_as_corners(points)
        path.set_stroke(ROAD, width=22, opacity=1).set_z_index(1)
        lane = DashedVMobject(path.copy(), num_dashes=28)
        lane.set_stroke(LANE, width=1.6, opacity=0.8).set_z_index(1)
        return path, lane

    @staticmethod
    def callout(text, color, point, width=4.8):
        rect = RoundedRectangle(width=width, height=0.82, corner_radius=0.18, color=color, stroke_width=2)
        rect.set_fill(color, opacity=0.16).move_to(point)
        label = Text(text, font=FONT, font_size=18, color=color, weight=BOLD).move_to(rect)
        return VGroup(rect, label)

    @staticmethod
    def strategy(title, detail, color):
        rect = RoundedRectangle(width=6.4, height=1.42, corner_radius=0.18, color=color, stroke_width=2)
        rect.set_fill("#111D2B", opacity=1)
        head = Text(title, font=FONT, font_size=22, color=color, weight=BOLD)
        sub = Text(detail, font=FONT, font_size=16, color=INK)
        VGroup(head, sub).arrange(DOWN, buff=0.12).move_to(rect)
        return VGroup(rect, head, sub)
