FROM mambaorg/micromamba:2.0.5
USER root
WORKDIR /app
ENV SEROTYPER_RUNTIME=/opt/runtime SEROTYPER_WORK=/data
COPY install.sh ./
RUN MICROMAMBA=/bin/micromamba ./install.sh && micromamba clean -afy
COPY run.sh ./
COPY serotyper ./serotyper
EXPOSE 8000
ENTRYPOINT []
CMD ["./run.sh", "--host", "0.0.0.0"]
