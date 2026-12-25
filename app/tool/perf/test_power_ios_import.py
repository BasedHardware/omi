import importlib.util
from pathlib import Path
import unittest
import xml.etree.ElementTree as ET

spec = importlib.util.spec_from_file_location('power_ios_import', Path(__file__).with_name('power_ios_import.py'))
importer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(importer)


def cell(text):
    element = ET.Element('cell')
    element.text = str(text)
    return element


def row(start, duration=0, **cells):
    result = {'start': cell(int(start * 1e9)), 'duration': cell(int(duration * 1e9))}
    result.update({key.replace('_', '-'): cell(text) for key, text in cells.items()})
    return result


def period(start, end, phase):
    return row(start, end - start, application_period=phase)



class _PowerTable:
    def __init__(self, rows):
        self.rows = rows


class PhaseWindowTests(unittest.TestCase):
    lifecycle = [period(0, 100, 'Foreground'), period(100, 396.08, 'Background')]

    def test_unlock_tail_like_m3c_is_trimmed_from_background(self):
        brightness = [row(0, brightness=64), row(100, brightness=16), row(393.07, brightness=63)]
        windows, _, unlock, bright = importer.phase_windows(self.lifecycle, brightness, 396.08)
        self.assertEqual(unlock, 393.07)
        self.assertEqual(bright, [])
        self.assertEqual(windows['background'], [(100, 393.07)])

    def test_lit_screen_inside_background_is_excluded_until_it_dims(self):
        brightness = [row(0, brightness=64), row(100, brightness=16), row(200, brightness=63),
                      row(203, brightness=60), row(205, brightness=16)]
        windows, _, unlock, bright = importer.phase_windows(self.lifecycle, brightness, 396.08)
        self.assertIsNone(unlock)
        self.assertEqual(bright, [(200, 205)])
        self.assertEqual(windows['background'], [(100, 200), (205, 396.08)])

    def test_aod_level_change_is_not_an_unlock(self):
        brightness = [row(0, brightness=64), row(100, brightness=16), row(200, brightness=30)]
        windows, _, unlock, bright = importer.phase_windows(self.lifecycle, brightness, 396.08)
        self.assertIsNone(unlock)
        self.assertEqual(bright, [])
        self.assertEqual(windows['background'], [(100, 396.08)])


class CoverageGuardTests(unittest.TestCase):
    def summary(self, rows, windows):
        return importer.phase_summary({'SystemPowerLevel': _PowerTable(rows)}, 42, windows)['system_power']

    def test_coverage_within_wall_time_reports_a_rate(self):
        power = self.summary([row(10, 50, power_usage=8), row(60, 50, power_usage=6)], [(10, 110)])
        self.assertEqual(power['pct_per_hr'], 7)
        self.assertEqual(power['coverage_s'], 100)
        self.assertNotIn('rejected', power)

    def test_duplicated_track_exceeding_wall_time_is_rejected(self):
        rows = [row(10, 100, power_usage=8), row(10, 100, power_usage=30)]
        power = self.summary(rows, [(10, 110)])
        self.assertIsNone(power['pct_per_hr'])
        self.assertEqual(power['coverage_s'], 200)
        self.assertEqual(power['rejected'], 'coverage_exceeds_wall')


if __name__ == '__main__':
    unittest.main()
