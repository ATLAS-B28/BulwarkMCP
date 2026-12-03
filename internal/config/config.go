// Package config loads gateway settings from environment variables into a typed struct.
package config

import (
	"errors"
	"fmt"
	"log/slog"
	"math"
	"net/url"
	"strconv"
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
	return cfg, nil
}

func valueOr(v, def string) string {
	if v == "" {
		return def
	}
	return v
}
