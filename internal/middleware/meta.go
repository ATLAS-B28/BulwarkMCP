package middleware

import "context"

type metaKey struct{}

type Meta struct {
	Client     string
	RCPMethods string
	Tools      string
	Decision   string
	Reason     string
}

func withMeta(ctx context.Context) (context.Context, *Meta) {
	m := &Meta{}
	return context.WithValue(ctx, metaKey{}, m), m
}

func MetaForm(ctx context.Context) *Meta {
	if m, ok := ctx.Value(metaKey{}).(*Meta); ok {
		return m
	}
	return &Meta{}
}
