import edu.mit.csail.sdg.alloy4.Err;
import edu.mit.csail.sdg.ast.Expr;

/**
 * Canonical string key of an Alloy expression, used to count syntactically
 * distinct submissions: the serialization of the canonicalized expression.
 * Two expressions get the same key only if the rules of
 * {@link ExprCanonicalizer} prove them equivalent, so the key never merges
 * different formulas.
 */
public class ExprKey {

    public static String key(Expr expr) throws Err {
        return ExprSerializer.serialize(ExprCanonicalizer.canonicalize(expr));
    }
}
