package main

import (
	"embed"
	"encoding/json"
	"errors"
	"fmt"
	"slices"
	"strings"
	"unicode"
	"unicode/utf8"

	api "github.com/HuskerMinion/techo5/echod/pkg/addonapi"
)

// Home Assistant supplies only curated copy. Tap values are fixed identifiers,
// never the displayed words or text from a microphone.
type page struct {
	Art      string
	Title    string
	Detail   string
	Body     string
	Choices  []string
	Nav      []string
	Progress float64
}

var labels = map[string]string{
	"repeat": "Repeat", "skip": "Skip", "clue": "Clue", "menu": "Menu",
	"back": "Back", "stop": "Stop",
}

func plain(s string, max int) bool {
	return strings.TrimSpace(s) != "" && utf8.RuneCountInString(s) <= max && strings.IndexFunc(s, unicode.IsControl) < 0
}

func readPage(raw string) (page, error) {
	var p page
	if len(raw) > 1024 || json.Unmarshal([]byte(raw), &p) != nil || !plain(p.Title, 26) ||
		!plain(p.Detail, 36) || !plain(p.Body, 400) || len(p.Choices) > 3 || len(p.Nav) > 4 || p.Progress < 0 || p.Progress > 1 {
		return p, errors.New("invalid page")
	}
	for _, choice := range p.Choices {
		if !plain(choice, 17) {
			return p, errors.New("invalid choice")
		}
	}
	for i, id := range p.Nav {
		if labels[id] == "" || id == "stop" || slices.Contains(p.Nav[:i], id) {
			return p, errors.New("invalid navigation")
		}
	}
	return p, nil
}

func (p page) allows(id string) bool {
	if id == "stop" || slices.Contains(p.Nav, id) {
		return true
	}
	for i := range p.Choices {
		if id == fmt.Sprintf("pick%d", i) {
			return true
		}
	}
	return false
}

func words(s, size, align string, bold bool, lines int) api.Block {
	return api.Block{Type: api.BlockText, Text: s, Size: size, Align: align, Bold: bold, MaxLines: lines}
}

//go:embed art/*.jpg
var illustrations embed.FS

// All names resolve to packaged artwork. Never turn received text into a path.
func artwork(id string) []byte {
	names := []string{"Elephant", "Zebra", "Octopus", "Penguin", "Giraffe", "Kangaroo", "Spider", "Beaver", "Panda", "Butterfly", "Hedgehog", "Bat", "Snail", "Reindeer", "Dolphin", "star"}
	if n := slices.Index(names, id); n >= 0 {
		b, _ := illustrations.ReadFile(fmt.Sprintf("art/animal%d.jpg", n))
		return b
	}
	if len(id) == 6 && strings.HasPrefix(id, "story") && id[5] >= '0' && id[5] <= '8' {
		b, _ := illustrations.ReadFile("art/" + id + ".jpg")
		return b
	}
	return nil
}

func (p page) scene(turn string) api.Block {
	title := words(p.Title, api.SizeBody, "start", true, 1)
	title.Weight = 1
	info := words(p.Detail, api.SizeSmall, "end", false, 1)
	header := api.Row(title, info)
	size := api.SizeTitle
	if utf8.RuneCountInString(p.Body) > 96 {
		size = api.SizeBody
	}
	rule := api.Divider()
	if p.Progress > 0 {
		rule = api.Block{Type: api.BlockProgress, Value: &p.Progress}
	}
	space := api.Spacer()
	space.Weight = 1
	body := words(p.Body, size, "center", true, 10)
	if size == api.SizeBody {
		body.Align = "start"
		body.Bold = false
	}
	if b := artwork(p.Art); len(b) > 0 {
		pic := api.ImageData(b)
		if !strings.HasPrefix(p.Art, "story") && p.Art != "star" {
			pic = api.Column(pic, words("Last: "+p.Art, api.SizeSmall, "center", false, 2))
		}
		pic.Weight = 1
		body.Weight = 4
		body = api.Row(body, pic)
	}
	blocks := []api.Block{header, rule, space, body, space}
	icons := map[string]string{"repeat": "mdi:volume-high", "clue": "mdi:lightbulb-outline", "menu": "mdi:view-grid", "stop": "mdi:stop", "skip": "mdi:skip-next", "back": "mdi:arrow-left"}
	// An old touch already in the socket must not choose on a new page.
	btn := func(id, label string) api.Block {
		key := id + "_" + turn[:12]
		b := api.Button(key, label, "")
		if icon, ok := icons[id]; ok {
			b = api.Chip(key, label, icon)
			b.Selected = id == "stop"
		}
		b.Weight = 1
		return b
	}
	if len(p.Choices) > 0 {
		var choices []api.Block
		for i, v := range p.Choices {
			choices = append(choices, btn(fmt.Sprintf("pick%d", i), v))
		}
		blocks = append(blocks, api.Row(choices...))
	}
	var nav []api.Block
	for _, id := range p.Nav {
		nav = append(nav, btn(id, labels[id]))
	}
	nav = append(nav, btn("stop", "Stop"))
	blocks = append(blocks, api.Row(nav...))
	root := api.Column(blocks...)
	root.Spacing = "small"
	return root
}

func idle() api.Block {
	return api.Column(words("Mira Kids", api.SizeTitle, "center", true, 1),
		words("Ask for a quiz, a game or a story.", api.SizeBody, "center", false, 2))
}
