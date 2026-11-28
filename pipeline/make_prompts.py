"""Write the three prompt splits. Species never repeat across splits, so held-out flowers are truly unseen:
  test.json  16 well-known flowers: the demo's progress frames + the final reported win rates (touched only for eval)
  dev.json   16 other flowers: used for decisions during the night (ablations, rollback gate)
  train.json 96 prompts over the remaining species (teacher examples + practice rounds)
Each item: {"id", "subject", "species"}. Fixed, written once; seeds for eval are fixed in the eval script."""
import json
from pathlib import Path

OUT = Path(__file__).resolve().parents[1] / "prompts"

TEST = [("a sunflower", "sunflower"), ("a red rose", "rose"), ("a purple tulip", "tulip"),
        ("a scarlet poppy", "poppy"), ("a white daisy", "daisy"), ("a pink lotus", "lotus"),
        ("a blue iris", "iris"), ("a branch of cherry blossom", "cherry blossom"), ("a sprig of lavender", "lavender"),
        ("a peach hibiscus", "hibiscus"), ("a yellow daffodil", "daffodil"), ("a magenta orchid", "orchid"),
        ("an orange tiger lily", "tiger lily"), ("a pink peony", "peony"), ("a blue hydrangea", "hydrangea"),
        ("a yellow dandelion", "dandelion")]

DEV = [("a pink camellia", "camellia"), ("a white magnolia", "magnolia"), ("an orange marigold", "marigold"),
       ("a red carnation", "carnation"), ("a deep red dahlia", "dahlia"), ("a blue cornflower", "cornflower"),
       ("a purple foxglove", "foxglove"), ("a blue morning glory", "morning glory"), ("a purple pansy", "pansy"),
       ("a purple crocus", "crocus"), ("a pink hyacinth", "hyacinth"), ("a king protea", "protea"),
       ("a frangipani", "frangipani"), ("a branch of wisteria", "wisteria"), ("a red fuchsia", "fuchsia"),
       ("a pink water lily", "water lily")]

TRAIN = [
    ("a pink cosmos", "cosmos"), ("a magenta cosmos", "cosmos"), ("an orange zinnia", "zinnia"),
    ("a red zinnia", "zinnia"), ("a yellow zinnia", "zinnia"), ("a red anemone", "anemone"),
    ("a purple anemone", "anemone"), ("a pink anemone", "anemone"), ("a peach ranunculus", "ranunculus"),
    ("a pink ranunculus", "ranunculus"), ("a red ranunculus", "ranunculus"), ("a yellow chrysanthemum", "chrysanthemum"),
    ("a bronze chrysanthemum", "chrysanthemum"), ("a pink gerbera", "gerbera"), ("an orange gerbera", "gerbera"),
    ("a sprig of bluebells", "bluebell"), ("a purple lupin", "lupin"), ("a pink lupin", "lupin"),
    ("a pink snapdragon", "snapdragon"), ("a pink sweet pea", "sweet pea"), ("a purple sweet pea", "sweet pea"),
    ("a purple petunia", "petunia"), ("a pink petunia", "petunia"), ("a sweet violet", "violet"),
    ("a yellow primrose", "primrose"), ("a yellow freesia", "freesia"), ("a red gladiolus", "gladiolus"),
    ("a red amaryllis", "amaryllis"), ("a bird of paradise flower", "bird of paradise"), ("a sprig of jasmine", "jasmine"),
    ("a white gardenia", "gardenia"), ("a honeysuckle", "honeysuckle"), ("a purple clematis", "clematis"),
    ("a pink clematis", "clematis"), ("a branch of lilac", "lilac"), ("a pink bougainvillea", "bougainvillea"),
    ("a pink azalea", "azalea"), ("a purple rhododendron", "rhododendron"), ("a red begonia", "begonia"),
    ("an orange begonia", "begonia"), ("a red geranium", "geranium"), ("a pink geranium", "geranium"),
    ("an orange nasturtium", "nasturtium"), ("an orange calendula", "calendula"),
    ("a black-eyed susan", "black-eyed susan"), ("a purple coneflower", "coneflower"), ("a red gaillardia", "gaillardia"),
    ("a sprig of heather", "heather"), ("a purple thistle", "thistle"), ("a pink cyclamen", "cyclamen"),
    ("a blue columbine", "columbine"), ("a pink bleeding heart", "bleeding heart"), ("a plum hellebore", "hellebore"),
    ("a passion flower", "passion flower"), ("a purple allium", "allium"), ("a blue agapanthus", "agapanthus"),
    ("a red poinsettia", "poinsettia"), ("an edelweiss", "edelweiss"), ("a yellow buttercup", "buttercup"),
    ("a sprig of forget-me-nots", "forget-me-not"), ("a sweet william", "sweet william"), ("a pink phlox", "phlox"),
    ("a purple verbena", "verbena"), ("a red salvia", "salvia"), ("a blue delphinium", "delphinium"),
    ("a pink hollyhock", "hollyhock"), ("a purple lisianthus", "lisianthus"), ("an orange gazania", "gazania"),
    ("a purple osteospermum", "osteospermum"), ("a strawflower", "strawflower"), ("a lavender scabiosa", "scabiosa"),
    ("a blue nigella", "nigella"), ("a red clover", "clover"), ("a pink oleander", "oleander"),
    ("an orange lantana", "lantana"), ("a pink lantana", "lantana"), ("a yellow mimosa sprig", "mimosa"),
    ("a blue plumbago", "plumbago"), ("a red ixora", "ixora"), ("a yellow yarrow", "yarrow"),
    ("a sprig of goldenrod", "goldenrod"), ("a blue chicory flower", "chicory"), ("a blue borage flower", "borage"),
    ("a pink impatiens", "impatiens"), ("a red celosia", "celosia"), ("a magenta gomphrena", "gomphrena"),
    ("a red anthurium", "anthurium"), ("a red and yellow heliconia", "heliconia"), ("a pink astilbe", "astilbe"),
    ("an orange canna", "canna"), ("a pink hoya cluster", "hoya"), ("a purple pasque flower", "pasque flower"),
    ("a yellow globeflower", "globeflower"), ("a purple balloon flower", "balloon flower"), ("a white snowdrop", "snowdrop"),
    ("a blue lobelia", "lobelia"),
]


def main():
    assert len(TEST) == 16 and len(DEV) == 16 and len(TRAIN) == 96, (len(TEST), len(DEV), len(TRAIN))
    sp = [set(s for _, s in x) for x in (TEST, DEV, TRAIN)]
    assert not (sp[0] & sp[1]) and not (sp[0] & sp[2]) and not (sp[1] & sp[2]), "species overlap across splits"
    assert len({s for s, _ in TEST + DEV + TRAIN}) == 128, "duplicate subject"
    OUT.mkdir(exist_ok=True)
    for name, items in (("test", TEST), ("dev", DEV), ("train", TRAIN)):
        rows = [{"id": f"{name}{i:02d}", "subject": s, "species": sp_} for i, (s, sp_) in enumerate(items)]
        path = OUT / f"{name}.json"
        if path.exists() and json.loads(path.read_text(encoding="utf-8")) != rows:
            raise SystemExit(f"{path} exists with different content; not overwriting")
        path.write_text(json.dumps(rows, indent=1), encoding="utf-8")
    print("species: test", len(sp[0]), "dev", len(sp[1]), "train", len(sp[2]))


if __name__ == "__main__":
    main()
