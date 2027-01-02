"""Author lookups list that person's newest papers, not the newest papers of anyone."""

import asyncio
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from test_doi_normalization import crossref as main


def work(title, year, *authors):
    return {
        "title": [title],
        "DOI": f"10.1000/{title.lower()}",
        "issued": {"date-parts": [[year]]},
        "author": [dict(zip(("given", "family"), author)) for author in authors],
    }


def lookup(author, *answers, max_results=5):
    request = AsyncMock(
        side_effect=[items if isinstance(items, Exception) else {"message": {"items": items}} for items in answers]
    )
    with patch.object(main, "crossref_get", request):
        payload = SimpleNamespace(author=author, max_results=max_results)
        answer = asyncio.run(main.get_crossref_works_by_author(payload))
    return answer.result or answer.error, [call.args[1] for call in request.await_args_list]


def titles(result):
    return [line.split(". ", 1)[1].rsplit(" (", 1)[0] for line in result.splitlines() if line[:1].isdigit()]


class AuthorWorksTest(unittest.TestCase):
    def test_only_the_named_author_newest_first(self):
        recent = [
            work("Catfish", 2027, ("Geoffrey", "Waldbieser"), ("Brian", "Hinton")),
            work("Lecture", 2026, ("G.", "Hinton")),
        ]
        relevant = [
            work("Backprop", 1986, ("David", "Rumelhart"), ("Geoffrey", "Hinton")),
            work("Lecture", 2026, ("G.", "Hinton")),
            work("Capsules", 2017, ("Geoffrey E.", "Hinton")),
        ]
        result, calls = lookup("Geoffrey Hinton", recent, relevant)
        self.assertEqual(titles(result), ["Lecture", "Capsules", "Backprop"])
        self.assertTrue(calls[0]["filter"].startswith("from-pub-date:"))
        self.assertNotIn("filter", calls[1])

    def test_enough_recent_works_need_one_request(self):
        recent = [work("Older", 2025, ("Ada", "Lovelace")), work("Newer", 2026, ("Ada", "Lovelace"))]
        result, calls = lookup("Ada Lovelace", recent, max_results=1)
        self.assertEqual(titles(result), ["Newer"])
        self.assertEqual(len(calls), 1)

    def test_a_failed_second_request_keeps_the_first_answer(self):
        recent = [work("Newer", 2026, ("Ada", "Lovelace"))]
        self.assertEqual(titles(lookup("Ada Lovelace", recent, TimeoutError())[0]), ["Newer"])
        self.assertEqual(lookup("Ada Lovelace", [], TimeoutError())[0], main._REQUEST_FAILED_MESSAGE)

    def test_incomplete_dates_do_not_break_the_order(self):
        undated = work("Undated", None, ("Ada", "Lovelace"))
        monthless = work("Monthless", 2021, ("Ada", "Lovelace"))
        monthless["issued"] = {"date-parts": [[2021, None]]}
        dated = work("Dated", 2021, ("Ada", "Lovelace"))
        dated["issued"] = {"date-parts": [[2021, 6, 1]]}
        result = lookup("Ada Lovelace", [], [undated, monthless, dated])[0]
        self.assertEqual(titles(result), ["Dated", "Monthless", "Undated"])

    def test_names_match_in_the_forms_people_type(self):
        for given, family, authors in (
            (
                "Émile Jean",
                "Lévy-Strauss",
                ("Emile Levy-Strauss", "Levy-Strauss, Émile", "E. Levy-Strauss", "Levy-Strauss", "emil levy strauss"),
            ),
            ("Jane", "Goodall", ("Dr. Jane Goodall", "Dame Jane Goodall", "Jane M. Goodall", "Prof. J. Goodall")),
            ("Søren", "Kierkegaard", ("Soren Kierkegaard", "Søren Kierkegaard")),
            ("Fei-Fei", "Li", ("Fei-Fei Li", "Fei Fei Li", "Feifei Li", "Li Fei-Fei")),
            ("M. S.", "Swaminathan", ("MS Swaminathan", "M S Swaminathan", "Dr. M.S. Swaminathan", "Ms. Swaminathan")),
        ):
            for author in authors:
                with self.subTest(author=author):
                    self.assertEqual(titles(lookup(author, [], [work("Paper", 2020, (given, family))])[0]), ["Paper"])

    def test_other_people_are_not_listed(self):
        for author, *others in (
            ("Wei Wang", ("Weiming", "Wang"), ("Wei", "Li")),
            ("Geoffrey E. Hinton", ("Geoffrey B.", "Hinton"), ("Brian", "Hinton")),
            ("Soren Kierkegaard", ("Line S.", "Kierkegaard")),
            ("MS Swaminathan", ("Arjun", "Swaminathan"), ("S. Upasana", "Ms")),
            ("Fei-Fei Li", ("Fei", "Li")),
            ("Li Li", ("Wei", "Li")),
        ):
            with self.subTest(author=author):
                items = [work(f"Paper{n}", 2026, other) for n, other in enumerate(others)]
                items.append({"title": ["Nobody"], "DOI": "10.1000/nobody"})
                self.assertEqual(lookup(author, items, [])[0], f"No recent works found for author '{author}'.")

    def test_works_by_a_group(self):
        item = {"title": ["Atlas"], "DOI": "10.1000/atlas", "author": [{"name": "ATLAS Collaboration"}]}
        for author in ("ATLAS Collaboration", "ATLAS"):
            self.assertEqual(titles(lookup(author, [item], [])[0]), ["Atlas"])
        item["author"] = [{"name": "Kerala University, MS Swaminathan Research Station"}]
        self.assertEqual(titles(lookup("MS Swaminathan", [item], [])[0]), [])


if __name__ == "__main__":
    unittest.main()
