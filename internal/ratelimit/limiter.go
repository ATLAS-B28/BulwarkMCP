package ratelimit

import (
	"context"
	"errors"
	"math"
	"sync"
	"time"
)

const numShards = 16

type bucket struct {
	tokens float64
	last   time.Time
}

type shard struct {
	mu      sync.Mutex
	buckets map[string]*bucket
}

type Limiter struct {
	rate    float64
	burst   float64
	idleTTL time.Duration
	now     func() time.Time
	shards  [numShards]shard
}

func New(rate float64, burst int) (*Limiter, error) {
	if rate <= 0 || math.IsNaN(rate) || math.IsInf(rate, 0) {
		return nil, errors.New("ratelimit: invalid rate")
	}
	if burst <= 0 {
		return nil, errors.New("ratelimit: invalid burst")
	}

	fullRefill := time.Duration(float64(burst) / rate * float64(time.Second))
	l := &Limiter{
		rate:    rate,
		burst:   float64(burst),
		idleTTL: max(fullRefill, time.Minute),
		now:     time.Now,
	}

	for i := range l.shards {
		l.shards[i].buckets = make(map[string]*bucket)
	}

	return l, nil
}

func (l *Limiter) Allow(key string) (allowed bool, retryAfter time.Duration) {
	now := l.now()
	s := &l.shards[fnv32(key)%numShards]
	s.mu.Lock()
	defer s.mu.Unlock()

	b, ok := s.buckets[key]
	if !ok {
		b = &bucket{tokens: l.burst, last: now}
		s.buckets[key] = b
	}
	if elapsed := now.Sub(b.last).Seconds(); elapsed > 0 {
		b.tokens = math.Min(l.burst, b.tokens+elapsed*l.rate)
		b.last = now
	}
	if b.tokens >= 1 {
		b.tokens--
		return true, 0
	}

	return false, time.Duration((1 - b.tokens) / l.rate * float64(time.Second))
}

func (l *Limiter) Len() int {
	n := 0
	for i := range l.shards {
		s := &l.shards[i]
		s.mu.Lock()
		n += len(s.buckets)
		s.mu.Unlock()
	}
	return n
}

func (l *Limiter) Run(ctx context.Context) {
	t := time.NewTicker(time.Minute)
	defer t.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-t.C:
			l.sweep(l.now())
		}
	}
}

func (l *Limiter) sweep(now time.Time) (removed int) {
	for i := range l.shards {
		s := &l.shards[i]
		s.mu.Lock()
		for key, b := range s.buckets {
			if now.Sub(b.last) >= l.idleTTL {
				delete(s.buckets, key)
				removed++
			}
		}
		s.mu.Unlock()
	}

	return removed
}

func fnv32(s string) uint32 {
	h := uint32(2166136261)
	for i := 0; i < len(s); i++ {
		h ^= uint32(s[i])
		h *= 16777619
	}
	return h
}
