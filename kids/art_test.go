package main

import (
	api "github.com/HuskerMinion/techo5/echod/pkg/addonapi"
	"strings"
	"testing"
)

func TestCloudArt(t *testing.T) {
	for _, id := range []string{"Elephant", "Zebra", "Octopus", "Penguin", "Giraffe", "Kangaroo", "Spider", "Beaver", "Panda", "Butterfly", "Hedgehog", "Bat", "Snail", "Reindeer", "Dolphin", "star", "story0", "story1", "story2", "story3", "story4", "story5", "story6", "story7", "story8"} {
		if len(artwork(id)) == 0 {
			t.Fatal(id)
		}
		p := page{Art: id, Title: "Cloud Club", Detail: "1 of 5", Body: strings.Repeat("Test ", 80), Choices: []string{"Lion", "Fox", "Bat"}, Nav: []string{"clue", "skip", "repeat", "menu"}}
		if e := api.ValidScene(api.OnPage, p.scene("123456789012"), nil); e != nil {
			t.Fatal(id, e)
		}
	}
	if artwork("../menu") != nil {
		t.Fatal("unlisted art")
	}
}
