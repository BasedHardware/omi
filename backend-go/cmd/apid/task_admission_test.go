package main

import "testing"

func TestTaskRoutesAwaitReminderSender(t *testing.T) {
	for _, unit := range registeredUnits() {
		for _, r := range unit.Declaration.Routes {
			switch r.Pattern {
			case "/v1/candidates/{candidate_id}/accept", "/v1/staged-tasks/promote":
				t.Errorf("%s registered without post-commit reminder delivery", r.Pattern)
			}
		}
	}
}
