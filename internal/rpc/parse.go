package rpc

import (
	"bytes"
	"encoding/json"
	"errors"
	"fmt"
)

type Call struct {
	Method string
	Tool   string
	ID     json.RawMessage
}

const MethodToolsCall = "tools/call"

func Parse(body []byte) ([]Call, error) {
	body = bytes.TrimSpace(body)
	if len(body) == 0 {
		return nil, errors.New("empty body")
	}
	if body[0] == '[' {
		var items []json.RawMessage
		if err := json.Unmarshal(body, &items); err != nil {
			return nil, err
		}
		if len(items) == 0 {
			return nil, errors.New("empty batch")
		}
		calls := make([]Call, 0, len(items))
		for _, it := range items {
			c, err := parseMessage(it)
			if err != nil {
				return nil, err
			}
			calls = append(calls, c)
		}
		return calls, nil
	}
	c, err := parseMessage(body)
	if err != nil {
		return nil, err
	}
	return []Call{c}, nil
}

func parseMessage(raw json.RawMessage) (Call, error) {
	var obj map[string]json.RawMessage
	if err := json.Unmarshal(raw, &obj); err != nil {
		return Call{}, err
	}
	if obj == nil {
		return Call{}, errors.New("message is not an object")
	}
	var c Call
	if v, ok := obj["method"]; ok {
		if err := json.Unmarshal(v, &c.Method); err != nil {
			return Call{}, fmt.Errorf("method must be a string")
		}
	}
	if v, ok := obj["id"]; ok {
		c.ID = v
	}
	if c.Method == MethodToolsCall {
		var params map[string]json.RawMessage
		if v, ok := obj["params"]; ok {
			_ = json.Unmarshal(v, &params)
		}
		if v, ok := params["name"]; ok {
			_ = json.Unmarshal(v, &c.Tool)
		}
	}
	return c, nil
}
