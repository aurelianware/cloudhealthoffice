# nginx-unprivileged: the official nginx build that runs as a non-root user
# (UID 101) and listens on 8080.
FROM nginxinc/nginx-unprivileged:1.27-alpine

USER root

# Add YAML MIME type (not included in nginx defaults)
RUN sed -i 's|text/plain\s*txt;|text/plain  txt;\n    text/yaml   yaml yml;|' /etc/nginx/mime.types

# Custom nginx configuration
COPY containers/api-docs/nginx.conf /etc/nginx/conf.d/default.conf

# Swagger UI HTML + SEO files
COPY src/api-docs/index.html /usr/share/nginx/html/index.html
COPY src/api-docs/sitemap.xml /usr/share/nginx/html/sitemap.xml
COPY src/api-docs/robots.txt /usr/share/nginx/html/robots.txt

# OpenAPI YAML specs
COPY api/openapi/ /usr/share/nginx/html/specs/

USER 101

EXPOSE 8080
