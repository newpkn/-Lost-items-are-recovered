"""NFR-4.4: the true match must be in the top 3 for at least 80% of the sample lost posts (Hit Rate@3).

The 40 sample posts and the rules agreed before the first run are in hit_rate/.
"""
import csv
from datetime import date, time
from pathlib import Path

from django.test import TestCase

from .models import Post
from .test_cases import FOUND, LOST, Sample

ROWS = Path(__file__).with_name("hit_rate") / "posts.csv"


class HitRate(Sample, TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.add_people()

    def test_true_match_is_in_the_top_three(self):
        with ROWS.open(encoding="utf-8-sig", newline="") as file:
            rows = list(csv.reader(file))[1:]
        posts, answers = {}, {}
        # Rows are saved in file order, so on equal scores the look-alikes rank above the true match.
        for code, group, other, item, category, color, place, day, clock, detail, _ in rows:
            kind = LOST if group == "ของหาย" else FOUND
            post = self.add_post(kind, self.u1 if kind == LOST else self.u2, item, category, color, place,
                                 date(2026, 12, int(day)))
            Post.objects.filter(pk=post.pk).update(event_time=time.fromisoformat(clock), public_detail=detail)
            posts[code] = post
            if kind == LOST:
                answers[code] = other
        self.assertEqual((len(posts), len(answers)), (40, 10))
        codes = {post.pk: code for code, post in posts.items()}

        self.be(self.u1)
        hits = 0
        for lost, answer in answers.items():
            pairs = self.see("matches", query=f"?post={posts[lost].pk}").context["pairs"]
            top = [codes[pair.pk] for pair in pairs]
            rank = top.index(answer) + 1 if answer in top else None
            hits += rank is not None
            print(f"{lost} {answer} rank={rank or '-'} top3=" +
                  " ".join(f"{codes[pair.pk]}:{pair.score}" for pair in pairs))
        rate = hits * 100 / len(answers)
        print(f"Hit Rate@3 = {hits}/{len(answers)} = {rate:.0f}%")
        self.assertGreaterEqual(rate, 80)
