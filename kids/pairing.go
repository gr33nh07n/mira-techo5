package main

import (
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"strings"
	"time"

	api "github.com/HuskerMinion/techo5/echod/pkg/addonapi"
)

// The private signing key stays on HA. ESPHome service arguments alone
// must never suffice to display or announce arbitrary text.
var publicHex string // injected by build.sh

func fingerprint(key ed25519.PublicKey) string {
	sum := sha256.Sum256(key)
	return hex.EncodeToString(sum[:8])
}

func (s *display) status() string {
	state := "idle"
	if s.turn != "" {
		state = "held"
		if s.shown {
			state = "visible"
		}
	}
	var nonce [16]byte
	rand.Read(nonce[:])
	s.challenge = hex.EncodeToString(nonce[:])
	s.validUntil = time.Now().Add(10 * time.Second)
	return strings.Join([]string{"kids1", state, fingerprint(s.key), s.challenge}, " ")
}

func signedBytes(challenge string, c api.CommandEvent) []byte {
	parts := []string{"mira-kids-v1", challenge, c.Command}
	for _, k := range []string{"turn", "previous", "page", "say"} {
		value, _ := c.Args[k].(string)
		if strings.IndexByte(value, 0) >= 0 {
			return nil
		}
		parts = append(parts, value)
	}
	return []byte(strings.Join(parts, "\x00"))
}

func (s *display) authorize(c api.CommandEvent) bool {
	if s.challenge == "" || len(s.key) != ed25519.PublicKeySize || !time.Now().Before(s.validUntil) {
		return false
	}
	raw, _ := c.Args["signature"].(string)
	sig, err := hex.DecodeString(raw)
	msg := signedBytes(s.challenge, c)
	if err != nil || msg == nil || !ed25519.Verify(s.key, msg, sig) {
		return false
	}
	s.challenge = ""
	return true
}
