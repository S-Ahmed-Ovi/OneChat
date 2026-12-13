FROM opensearchproject/opensearch:2.18.0
# ICU analysis gives Unicode-aware tokenising and folding for Bangla text.
RUN /usr/share/opensearch/bin/opensearch-plugin install --batch analysis-icu
