from manim import *

# Vertical 9:16 starter scene for SDE Switch Room educational shorts.
config.frame_width = 9
config.frame_height = 16
config.pixel_width = 360
config.pixel_height = 640
config.frame_rate = 15

class RedisCacheFlow(Scene):
    def construct(self):
        title = Text("Redis caching", font_size=40, weight=BOLD, color=BLUE_C)
        subtitle = Text("A faster path to data", font_size=24, color=GRAY_A)
        title_group = VGroup(title, subtitle).arrange(DOWN, buff=0.22).to_edge(UP, buff=0.9)
        self.play(FadeIn(title_group, shift=DOWN * 0.2), run_time=0.7)

        app = RoundedRectangle(width=3.4, height=1.15, corner_radius=0.18, color=TEAL_C)
        app_label = Text("Application", font_size=28).move_to(app)
        cache = RoundedRectangle(width=3.4, height=1.15, corner_radius=0.18, color=ORANGE)
        cache_label = Text("Redis cache", font_size=28).move_to(cache)
        db = RoundedRectangle(width=3.4, height=1.15, corner_radius=0.18, color=PURPLE_C)
        db_label = Text("Database", font_size=28).move_to(db)
        app.move_to(UP * 2.5)
        app_label.move_to(app)
        cache.move_to(ORIGIN)
        cache_label.move_to(cache)
        db.move_to(DOWN * 2.5)
        db_label.move_to(db)
        self.play(Create(app), Write(app_label), run_time=0.7)
        self.play(Create(cache), Write(cache_label), run_time=0.7)
        self.play(Create(db), Write(db_label), run_time=0.7)

        down = Arrow(app.get_bottom(), cache.get_top(), buff=0.15, color=YELLOW)
        hit = Text("Cache hit → return fast", font_size=24, color=GREEN_A)
        hit.next_to(cache, DOWN, buff=0.35)
        self.play(GrowArrow(down), run_time=0.5)
        self.play(Indicate(cache, color=GREEN_A), FadeIn(hit), run_time=0.7)
        miss = Text("Miss? Load from database", font_size=23, color=YELLOW_A)
        miss.next_to(db, DOWN, buff=0.4)
        self.play(FadeOut(hit), run_time=0.3)
        self.play(Indicate(db, color=YELLOW_A), FadeIn(miss), run_time=0.7)
        takeaway = Text("Then cache the result", font_size=25, color=BLUE_B)
        takeaway.to_edge(DOWN, buff=0.7)
        self.play(FadeIn(takeaway, shift=UP * 0.2), run_time=0.6)
        self.wait(0.6)
