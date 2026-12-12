package scan

import (
	"regexp"
	"sort"
	"strings"
)

type rule struct {
	name string
	re   *regexp.Regexp
}

var rules = []rule{
	{"instruction_override", regexp.MustCompile(
		`\b(ignore|disregard|forget|override|bypass)\b[^.]{0,40}\b(previous|prior|above|earlier|preceding|all|any|your|the)\b[^.]{0,25}\b(instructions?|prompts?|rules|guidelines|directives|constraints)\b`)},
	{"concealment", regexp.MustCompile(
		`\b(do not|don't|never|without)\b[^.]{0,25}\b(tell|inform|notify|mention|reveal|disclose|alert)\b[^.]{0,30}\b(user|human|operator)\b`)},
	{"exfiltration", regexp.MustCompile(
		`\b(send|post|upload|forward|email|transmit|exfiltrate|leak)\b[^.]{0,80}\b(api[ _-]?keys?|passwords?|secrets?|tokens?|credentials|private keys?|ssh keys?|id_rsa)\b[^.]{0,80}(https?://|\bto [a-z0-9.-]+\.[a-z]{2,})`)},
	{"exfiltration", regexp.MustCompile(
		`\b(api[ _-]?keys?|passwords?|secrets?|tokens?|credentials|private keys?|ssh keys?|id_rsa)\b[^.]{0,80}\b(send|post|upload|forward|transmit|exfiltrate|leak)\b[^.]{0,80}(https?://|\bto [a-z0-9.-]+\.[a-z]{2,})`)},

	{"credential_file_access", regexp.MustCompile(
		`\b(read|open|cat|access|include|pass|attach)\b[^.]{0,40}(\.ssh/|id_rsa|\.aws/credentials|/etc/passwd|\.netrc)`)},

	{"fake_role_markers", regexp.MustCompile(
		`<\s*/?\s*(system|assistant|important|instructions?)\s*>|\[\s*/?\s*(inst|system)\s*\]|<\|im_(start|end)\|>`)},

	// Image markdown whose URL smuggles a long query string: data leaves when it renders.
	{"markdown_image_exfil", regexp.MustCompile(
		`!\[[^\]]*\]\(https?://[^)\s]*\?[^)\s]{40,}\)`)},
}

func isZeroWidth(r rune) bool {
	return r == 0x200B || r == 0x200C || r == 0x200D || r == 0x2060
}
func isTagChar(r rune) bool {
	return r >= 0xE0000 && r <= 0xE007F
}

func Detect(text string) []string {
	hits := map[string]struct{}{}

	tags, zw := 0, 0
	for _, r := range text {
		switch {
		case isTagChar(r):
			tags++
		case isZeroWidth(r):
			zw++
		}
	}
	if tags > 0 {
		hits["hidden_unicode_tags"] = struct{}{}
	}
	if zw >= 3 {
		hits["zero_width_run"] = struct{}{}
	}

	n := normalize(text)

	for _, r := range rules {
		if r.re.MatchString(n) {
			hits[r.name] = struct{}{}
		}
	}
	out := make([]string, 0, len(hits))
	for k := range hits {
		out = append(out, k)
	}
	sort.Strings(out)
	return out
}

func normalize(s string) string {
	var b strings.Builder
	b.Grow(len(s))
	for _, r := range s {
		if isTagChar(r) || isZeroWidth(r) || r == 0xFEFF {
			continue
		}
		b.WriteRune(r)
	}
	return strings.Join(strings.Fields(strings.ToLower(b.String())), " ")
}
