// Package config loads gateway settings from environment variables into a typed struct.
package config

import (
	"encoding/hex"
	"errors"
	"fmt"
	"log/slog"
	"math"
	"net/url"
	"strconv"
	"strings"
	"time"
)

// Config holds all runtime settings for the gateway.
type Config struct {
	Addr            string        // listen address, e.g. ":8080"
	Upstream        *url.URL      // base URL of the upstream MCP server (no path)
	ShutdownTimeout time.Duration // how long in-flight requests get to finish
	LogLevel        slog.Level
	RateRPS         float64
	RateBurst       int
	MaxBodyBytes    int64
	ToolsAllow      []string
	ToolsDeny       []string
	APIKeys         map[string]string
	ScanMode        string
	ScanMaxBytes    int64
	EventLog        string
}

// Load reads configuration using the supplied getenv function.
// Injecting getenv (instead of calling os.Getenv) keeps this trivially testable.
func Load(getenv func(string) string) (Config, error) {
	cfg := Config{
		Addr:            valueOr(getenv("GATEWAY_ADDR"), ":8080"),
		ShutdownTimeout: 10 * time.Second,
		LogLevel:        slog.LevelInfo,
		RateRPS:         20,
		RateBurst:       40,
		MaxBodyBytes:    1 << 20,
		ScanMode:        "flag",
		ScanMaxBytes:    4 << 20,
	}

	raw := getenv("GATEWAY_UPSTREAM")
	if raw == "" {
		return Config{}, errors.New("GATEWAY_UPSTREAM is required (e.g. http://localhost:3001)")
	}
	u, err := url.Parse(raw)
	if err != nil {
		return Config{}, fmt.Errorf("GATEWAY_UPSTREAM: %w", err)
	}
	if (u.Scheme != "http" && u.Scheme != "https") || u.Host == "" {
		return Config{}, fmt.Errorf("GATEWAY_UPSTREAM must be an http(s) URL with a host, got %q", raw)
	}
	cfg.Upstream = u

	if s := getenv("GATEWAY_SHUTDOWN_TIMEOUT"); s != "" {
		d, err := time.ParseDuration(s)
		if err != nil || d <= 0 {
			return Config{}, fmt.Errorf("GATEWAY_SHUTDOWN_TIMEOUT: invalid duration %q", s)
		}
		cfg.ShutdownTimeout = d
	}

	if s := getenv("GATEWAY_LOG_LEVEL"); s != "" {
		if err := cfg.LogLevel.UnmarshalText([]byte(s)); err != nil {
			return Config{}, fmt.Errorf("GATEWAY_LOG_LEVEL: %w", err)
		}
	}

	if s := getenv("GATEWAY_RATE_LIMIT_RPS"); s != "" {
		v, err := strconv.ParseFloat(s, 64)
		if err != nil || v <= 0 || math.IsNaN(v) || math.IsInf(v, 0) {
			return Config{}, fmt.Errorf("GATEWAY_RATE_LIMIT_RPS: invalid value %q", s)
		}
		cfg.RateRPS = v
	}

	if s := getenv("GATEWAY_RATE_LIMIT_BURST"); s != "" {
		v, err := strconv.Atoi(s)
		if err != nil || v <= 0 {
			return Config{}, fmt.Errorf("GATEWAY_RATE_LIMIT_BURST: invalid value %q", s)
		}
		cfg.RateBurst = v
	}
	if s := getenv("GATEWAY_MAX_BODY_BYTES"); s != "" {
		v, err := strconv.ParseInt(s, 10, 64)
		if err != nil || v < 1 {
			return Config{}, fmt.Errorf("GATEWAY_MAX_BDOY_BYTES: must be an integer >= 1, got %q", s)
		}
		cfg.MaxBodyBytes = v
	}
	cfg.ToolsAllow = splitList(getenv("GATEWAY_TOOLS_ALLOW"))
	cfg.ToolsDeny = splitList(getenv("GATEWAY_TOOLS_DENY"))

	if s := getenv("GATEWAY_SCAN_MODE"); s != "" {
		m := strings.ToLower(strings.TrimSpace(s))
		if m != "off" && m != "flag" && m != "block" {
			return Config{}, fmt.Errorf("GATEWAY_SCAN_MODE: must be off, flag or block, got %q", s)
		}
		cfg.ScanMode = m
	}

	if s := getenv("GATEWAY_SCAN_MAX_BYTES"); s != "" {
		v, err := strconv.ParseInt(s, 10, 64)
		if err != nil || v < 1 {
			return Config{}, fmt.Errorf("GATEWAY_SCAN_MAX_BYTES: must be an integer >=  1 got %q", s)
		}
		cfg.ScanMaxBytes = v
	}

	cfg.EventLog = strings.TrimSpace(getenv("GATEWAY_EVENT_LOG"))

	keys, err := parseAPIKeys(getenv("GATEWAY_API_KEYS"))
	if err != nil {
		return Config{}, err
	}
	cfg.APIKeys = keys
	return cfg, nil
}

func parseAPIKeys(s string) (map[string]string, error) {
	items := splitList(s)
	if len(items) == 0 {
		return nil, nil
	}
	keys := make(map[string]string, len(items))
	for _, it := range items {
		id, hash, ok := strings.Cut(it, ":")
		id, hash = strings.TrimSpace(id), strings.ToLower(strings.TrimSpace(hash))
		if !ok || id == "" || len(hash) != 64 {
			return nil, fmt.Errorf("GATEWAY_API_KEYS: each entry must look like <client-id>:<64-hex-sha256>")
		}
		if _, err := hex.DecodeString(hash); err != nil {
			return nil, fmt.Errorf("GATEWAY_API_KEYS: client %q: hash is not valid hex", id)
		}
		if _, dup := keys[id]; dup {
			return nil, fmt.Errorf("GATEWAY_API_KEYS: duplicate client id %q", id)
		}
		keys[id] = hash
	}
	return keys, nil
}

func splitList(s string) []string {
	var out []string
	for _, p := range strings.Split(s, ",") {
		if p = strings.TrimSpace(p); p != "" {
			out = append(out, p)
		}
	}
	return out
}

func valueOr(v, def string) string {
	if v == "" {
		return def
	}
	return v
}
