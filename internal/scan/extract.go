package scan

import (
	"bytes"
	"encoding/json"
	"sort"
	"strings"
)

func inspect(body []byte) (hits []string, id json.RawMessage) {
	var v any
	if err := json.NewDecoder(bytes.NewReader(body)).Decode(&v); err != nil {
		return Detect(string(body)), nil
	}
	var parts []string
	collect(v, &parts)

	var obj map[string]json.RawMessage
	if json.Unmarshal(body, &obj) == nil {
		id = obj["id"]
	}
	return Detect(strings.Join(parts, "\n")), id
}

func collect(v any, out *[]string) {
	switch t := v.(type) {
	case string:
		*out = append(*out, t)
	case []any:
		for _, e := range t {
			collect(e, out)
		}
	case map[string]any:
		keys := make([]string, 0, len(t))
		for k := range t {
			keys = append(keys, k)
		}
		sort.Strings(keys)
		for _, k := range keys {
			collect(t[k], out)
		}
	}
}
